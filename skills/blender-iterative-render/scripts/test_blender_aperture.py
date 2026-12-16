import unittest
from blender_aperture import aperture, seam_errors


class TestClosure(unittest.TestCase):
    def test_additive_conflict(self):
        # Surprise + blink leaks; squint + blink overtravels.
        for offset in (-.4, .2):
            self.assertTrue(any(seam_errors([.7 + offset - .7], True)))
            self.assertEqual(aperture(.7, offset, 1), 0)
            self.assertEqual(seam_errors([aperture(.7, offset, 1)], True), (False, False))

    def test_partial_press(self):
        self.assertAlmostEqual(aperture(0, .6, .75), .15)
        self.assertEqual(aperture(.75, .75, 0), 1)
        self.assertEqual(aperture(.1, -.3, 0), 0)
        self.assertEqual(seam_errors([.2, -.01], False), (True, False))
        with self.assertRaises(ValueError):
            aperture(.7, float('nan'), 1)
        with self.assertRaises(ValueError):
            seam_errors([], True)


if __name__ == '__main__':
    unittest.main()
