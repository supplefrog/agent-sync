"""Native Blender 5.3 group builder. No bpy changes until explicitly called.

Build at intended render dimensions. Wire the 'Negative' output to a scene
using the stock's AgX view, OR 'Print' to Standard / None / EV 0 / gamma 1.
Print includes AgX, calibration and grain. Input is opaque linear Combined.
"""
from math import e, hypot
import json
from pathlib import Path
import numpy as np
import bpy
from film_grade import Calibration, KNOTS, LUMA, SPLIT
from optics_model import Film, PSF, exponential


class Graph:
    def __init__(self):
        self.tree = bpy.data.node_groups.new('35 mm | optical print', 'CompositorNodeTree')
        for name, direction in [('Image','INPUT'), ('Print','OUTPUT'), ('Negative','OUTPUT')]:
            self.tree.interface.new_socket(name=name, in_out=direction, socket_type='NodeSocketColor')
        self.depth, self.rows = {}, {}
        self.section = 'Lens'

    def node(self, kind, *values, **attrs):
        n = self.tree.nodes.new(kind)
        for key, value in attrs.items():
            setattr(n, key, value)
        depth = 0
        for i, value in enumerate(values):
            if isinstance(value, bpy.types.NodeSocket):
                self.tree.links.new(value, n.inputs[i])
                depth = max(depth, self.depth[value.node]+1)
            elif value is not None:
                if n.inputs[i].type == 'VECTOR' and np.isscalar(value):
                    value = (value,)*3
                n.inputs[i].default_value = value
        self.depth[n] = depth
        row = self.rows.get(depth, 0)
        self.rows[depth] = row+1
        n.location = (depth*224, -row*344)
        n.label = self.section+' / '+attrs.get('operation', n.bl_label).title()
        n.width = 175
        n.show_preview = False
        return n.outputs

    def m(self, op, *args):
        return self.node('ShaderNodeMath', *args, operation=op)[0]

    def v(self, op, *args):
        return self.node('ShaderNodeVectorMath', *args, operation=op)[int(op=='DOT_PRODUCT')]

    def kernel(self, image, rgb, label):
        h, w = rgb.shape[:2]
        rgba = np.ones((h,w,4), dtype='f')
        rgba[..., :3] = rgb
        rgba[..., 3] = 0
        rgba[h//2, w//2, 3] = 1
        im = bpy.data.images.new(label, width=w, height=h, alpha=True, float_buffer=True)
        im.colorspace_settings.name = 'Non-Color'
        im.alpha_mode = 'CHANNEL_PACKED'
        im.pixels.foreach_set(rgba.ravel())
        im.pack()
        source = self.node('CompositorNodeImage', image=im)[0]
        return self.node('CompositorNodeConvolve', image, 'Color', None, source, False)[0]


def lens(g, image, w, h, film):
    v, m = g.v, g.m
    coords = g.node('CompositorNodeImageCoordinates', image)
    delta = v('SUBTRACT', coords['Normalized'], (.5,.5,0))
    radius = hypot(w-1, h-1)*.5
    dp = v('MULTIPLY', delta, (w/radius,h/radius,0))
    r2 = v('DOT_PRODUCT', dp, dp)
    shift = v('MULTIPLY', delta, m('MULTIPLY', r2, film.ca_px/(2*radius)))
    channels = []
    for i, op in enumerate(('SUBTRACT', None, 'ADD')):
        mapped = image
        if op:
            # Map UV uses Z as coverage; Image Coordinates supplies Z=0.
            uv = v('ADD', v(op, coords['Normalized'], shift), (0,0,1))
            mapped = g.node('CompositorNodeMapUV', image, uv, 'Bilinear', 'Extend', 'Extend')[0]
        channels.append(g.node('CompositorNodeSeparateColor', mapped)[i])
    image = g.node('CompositorNodeCombineColor', *channels)[0]
    if film.mtf_sigma > 0:
        yy, xx = np.mgrid[-2:3,-2:3]
        k = np.exp(-.5*(xx*xx+yy*yy)/film.mtf_sigma**2)
        image = g.kernel(image, (k/k.sum())[...,None], 'Optics | lens MTF')
    field = (36*radius/(w*film.focal_mm))**2
    cos4 = m('POWER', m('MULTIPLY_ADD', r2, field, 1.), -2.)
    return v('MULTIPLY', image, m('MULTIPLY_ADD', cos4, film.falloff, 1-film.falloff)), coords['Pixel']


def emulsion(g, image, w, film):
    v, m = g.v, g.m
    g.section = 'Backscatter'
    y = v('DOT_PRODUCT', image, LUMA)
    high = m('MAXIMUM', m('SUBTRACT', y, film.threshold), 0)
    active = m('MULTIPLY', m('DIVIDE', high, m('ADD', high, .42)),
               m('DIVIDE', high, m('MULTIPLY_ADD', high, 1/film.donor_limit, 1)))
    donor = v('MULTIPLY', v('MAXIMUM', image, 0), m('DIVIDE', active, m('MAXIMUM', 1e-8, y)))
    # One full-resolution packed RGB PSF. No resampling of the wider wings.
    kernels = [(exponential(radius*w/1920), np.float32(weights)*film.scatter) for radius, weights in PSF]
    n = len(kernels[-1][0])
    kernel = np.zeros((n,n,3), 'f')
    for k, weights in kernels:
        a = (n-len(k))//2
        kernel[a:a+len(k),a:a+len(k)] += k[...,None]*weights
    glow = g.kernel(donor, kernel, 'Optics | three-band halation')
    loss = v('MULTIPLY', donor, kernel.sum(axis=(0,1),dtype='d'))
    image = v('ADD', v('SUBTRACT', image, loss), glow)
    g.section = 'Toe & shoulder'
    toe = v('DIVIDE', film.preflash, v('MULTIPLY_ADD', v('MAXIMUM', image, 0), 1/.017, 1))
    over = v('MAXIMUM', v('SUBTRACT', image, film.knee), 0)
    shoulder = v('DIVIDE', over, v('MULTIPLY_ADD', over, 1/film.shoulder_span, 1))
    return v('ADD', v('ADD', v('MINIMUM', image, film.knee), shoulder), toe)


def print_view(g, image, pixel, film, grade):
    v, m = g.v, g.m
    g.section = 'AgX'
    display = g.node('CompositorNodeConvertToDisplay', v('MULTIPLY', image, 2**film.ev))[0]
    view = display.node.view_settings
    view.view_transform, view.look = 'AgX', film.look
    if grade != Calibration():
        g.section = 'Print calibration'
        x = v('MINIMUM', v('MAXIMUM', display, 1e-6), 1-1e-6)
        odds = g.node('ShaderNodeSeparateXYZ', v('DIVIDE', x, v('SUBTRACT', 1, x)))
        z = g.node('ShaderNodeCombineXYZ', *(m('LOGARITHM', ch, e) for ch in odds))[0]
        y = v('DOT_PRODUCT', z, LUMA)
        # Vector offsets of the C1 spline (first value plus interval differences).
        offsets = np.asarray(grade.tone)[:,None] + np.asarray(grade.split)[:,None]*SPLIT
        bias = v('MULTIPLY_ADD', y, 1-grade.saturation, offsets[0])
        for a, b, step in zip(KNOTS, KNOTS[1:], np.diff(offsets, axis=0)):
            t = g.node('ShaderNodeMapRange', y, float(a), float(b), 0, 1, interpolation_type='SMOOTHSTEP')[0]
            bias = v('MULTIPLY_ADD', t, step, bias)
        mapped = v('MULTIPLY_ADD', z, -grade.saturation, v('MULTIPLY', bias, -1))
        display = v('DIVIDE', 1, v('ADD', 1, v('POWER', e, mapped)))
    g.section = 'Dye grain'
    frame = g.node('CompositorNodeSceneTime')['Frame']
    white = g.node('ShaderNodeTexWhiteNoise', pixel, frame, noise_dimensions='4D')['Color']
    y = v('DOT_PRODUCT', display, LUMA)
    gate = m('SUBTRACT', 1, m('EXPONENT', m('MULTIPLY', y, -1/.09)))
    gain = m('MULTIPLY', gate, m('POWER', m('MAXIMUM', m('SUBTRACT', 1, y), 0), 1.25))
    jitter = v('MULTIPLY', v('SUBTRACT', white, .5), 12**.5*film.grain_dn/255)
    rgb = v('MULTIPLY_ADD', jitter, gain, display)
    # Invert Standard only, never try to invert a lossy AgX view transform.
    return g.node('CompositorNodeConvertToDisplay', v('MINIMUM', v('MAXIMUM', rgb, 0), 1), True)[0]


def build_group(width=1920, height=1080, *, film=Film(), calibration=Calibration(), metrics=None):
    """Return a new standalone compositor group; never install or save a scene."""
    if metrics:
        data = json.loads(Path(metrics).read_text())
        film, calibration = Film(**data['film']), Calibration(**data['calibration'])
    g = Graph()
    image = g.node('NodeGroupInput')[0]
    lens_image, pixel = lens(g, image, width, height, film)
    negative = emulsion(g, lens_image, width, film)
    final = print_view(g, negative, pixel, film, calibration)
    g.section = 'Standard / EV 0'
    g.node('NodeGroupOutput', final, negative)
    return g.tree
