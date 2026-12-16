import unittest
import numpy as np
import blender_loft_fit as fit


class Geometry(unittest.TestCase):
    def test_offset_ellipse_caps(self):
        body = fit.Loft([[0,2,4,1,-1],[10,4,6,1,-1]])
        xyz = np.array([[4.,-1,5],[1,3,5],[1,6,10],[4,-1,-1]])
        g,_ = body.radial(xyz)
        np.testing.assert_allclose(g,[0,-1,1,np.inf])

    def test_degenerate_rejected(self):
        with self.assertRaises(ValueError):
            fit.Loft([[0,1,1,0,0],[0,1,1,0,0]])
        with self.assertRaises(ValueError):
            fit.Loft([[0,1,1,0,0],[1,1,1,0,0]]).radial(np.zeros((1,3)))

    def test_simple_contact(self):
        body = fit.Loft([[0,5,5,0,0],[10,5,5,0,0]])
        points = np.array([[4.,0.,3.],[0,4,3],[-4,0,3],[0,-4,3]])
        edges = np.array([[0,1],[1,2],[2,3],[3,0]])
        out = fit.fit(points,edges,body,clearance=1)
        np.testing.assert_allclose(body.radial(out)[0],1)
        np.testing.assert_allclose(points[:,2],out[:,2])
        np.testing.assert_allclose(out[:,:2],1.5*points[:,:2])

    def test_relax(self):
        a = np.arange(48)*np.pi/24
        rings = [np.column_stack((100*np.cos(a),100*np.sin(a),a*0+z)) for z in (0, 50, 100)]
        p = np.vstack(rings)
        edges = np.array([(i, i+1 if i%48!=47 else i-47) for i in range(144)]
                         + [(i,i+48) for i in range(96)])
        body = fit.Loft([[0,75,75,0,0],[50,85,108,5,0],[100,79,80,0,0]])
        local = fit.fit(p, edges, body)
        relaxed = fit.relax(local, p, edges, body)
        self.assertGreaterEqual(body.radial(relaxed)[0].min(),4.49)
        self.assertLess(fit.report(relaxed,p,edges,body)["edge_abs_mean_pct"],
                        fit.report(local,p,edges,body)["edge_abs_mean_pct"])
        np.testing.assert_array_equal(p[:,2], relaxed[:,2])
        with self.assertRaises(ValueError):
            fit.fit(p, [[1,1]], body)


if __name__ == "__main__":
    unittest.main()
