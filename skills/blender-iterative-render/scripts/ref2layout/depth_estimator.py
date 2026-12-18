"""Metric depth estimation module for ref2layout (HuggingFace Depth-Anything-V2-Metric)."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import torch
from PIL import Image

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

DEFAULT_MODEL = "depth-anything/Depth-Anything-V2-Metric-Outdoor-Base-hf"


@dataclass
class DepthResult:
    depth_metric: np.ndarray  # float32 (H, W) planar camera-Z depth in meters
    depth_vis_bgr: np.ndarray  # uint8 (H, W, 3) BGR visualization
    model_id: str
    device: str
    max_depth_m: float
    model_load_s: float
    inference_s: float
    peak_vram_mb: float
    min_depth_m: float
    median_depth_m: float
    max_pred_depth_m: float


def colorize_metric_depth(depth_metric: np.ndarray) -> np.ndarray:
    """Create a high-contrast perceptual inverse-depth visualization (BGR uint8)."""
    inv_d = 1.0 / np.clip(depth_metric, 0.1, None)
    lo = float(np.percentile(inv_d, 1.0))
    hi = float(np.percentile(inv_d, 99.2))
    if hi - lo < 1e-6:
        norm = np.zeros_like(inv_d, dtype=np.uint8)
    else:
        norm = np.clip((inv_d - lo) / (hi - lo), 0.0, 1.0)
        norm = (norm * 255.0).astype(np.uint8)
    return cv2.applyColorMap(norm, cv2.COLORMAP_INFERNO)


def estimate_metric_depth(
    image_path: Path,
    model_id: str = DEFAULT_MODEL,
    device: str = "auto",
    use_fp16: bool = False,
) -> DepthResult:
    """Run metric monocular depth estimation on CUDA (or CPU fallback)."""
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    if device == "auto":
        dev = "cuda" if torch.cuda.is_available() else "cpu"
    else:
        dev = device

    if dev == "cuda" and torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()

    t_load0 = time.perf_counter()
    processor = AutoImageProcessor.from_pretrained(model_id)
    dtype = torch.float16 if (use_fp16 and dev == "cuda") else torch.float32
    model = AutoModelForDepthEstimation.from_pretrained(model_id, dtype=dtype)
    model = model.to(dev).eval()
    if dev == "cuda":
        torch.cuda.synchronize()
    model_load_s = time.perf_counter() - t_load0

    max_depth_m = float(getattr(model.config, "max_depth", 80.0) or 80.0)

    im = Image.open(image_path).convert("RGB")
    W, H = im.size

    if dev == "cuda":
        torch.cuda.synchronize()
    t_inf0 = time.perf_counter()
    inputs = processor(images=im, return_tensors="pt")
    inputs = {k: v.to(dev, dtype=dtype if v.is_floating_point() else None) for k, v in inputs.items()}
    with torch.no_grad():
        outputs = model(**inputs)
        pred = outputs.predicted_depth.float()
        pred = torch.nn.functional.interpolate(
            pred.unsqueeze(1),
            size=(H, W),
            mode="bicubic",
            align_corners=False,
        ).squeeze(0).squeeze(0)
        depth_np = pred.cpu().numpy().astype(np.float32)
    if dev == "cuda":
        torch.cuda.synchronize()
    inference_s = time.perf_counter() - t_inf0

    peak_vram_mb = (
        float(torch.cuda.max_memory_allocated() / (1024.0 ** 2))
        if (dev == "cuda" and torch.cuda.is_available())
        else 0.0
    )

    depth_np = np.clip(depth_np, 0.05, max_depth_m)
    depth_vis_bgr = colorize_metric_depth(depth_np)

    return DepthResult(
        depth_metric=depth_np,
        depth_vis_bgr=depth_vis_bgr,
        model_id=model_id,
        device=dev,
        max_depth_m=max_depth_m,
        model_load_s=round(model_load_s, 4),
        inference_s=round(inference_s, 4),
        peak_vram_mb=round(peak_vram_mb, 2),
        min_depth_m=round(float(depth_np.min()), 3),
        median_depth_m=round(float(np.median(depth_np)), 3),
        max_pred_depth_m=round(float(depth_np.max()), 3),
    )
