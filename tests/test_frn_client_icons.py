"""Tests for the FRN participant icon renderer."""

import unittest

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor

from funkgateway.integrations.frn_client_icons import (
    normalize_client_type,
    participant_icon,
)


class FrnClientIconTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_client_types(self):
        for kind in (0, 1, 2):
            self.assertEqual(normalize_client_type(kind), kind)
            self.assertEqual(normalize_client_type(str(kind)), kind)
            self.assertEqual(normalize_client_type(f" {kind} "), kind)

    def test_android_fallback(self):
        for value in (None, "", "unknown", -1, 3):
            self.assertEqual(normalize_client_type(value), 1)

    def test_all_types_and_colors_render(self):
        for kind in (0, 1, 2):
            for color in ("#2E7D32", "#D32F2F", "#F57C00"):
                with self.subTest(kind=kind, color=color):
                    icon = participant_icon(kind, color)
                    self.assertFalse(icon.isNull())
                    image = icon.pixmap(24, 36).toImage()

                    self.assertFalse(image.isNull())
                    pixels = [
                        image.pixelColor(x, y)
                        for y in range(image.height())
                        for x in range(image.width())
                    ]

                    self.assertTrue(any(
                        pixel.alpha() == 0 for pixel in pixels
                    ))
                    self.assertTrue(any(
                        pixel.alpha() > 0
                        and pixel.name() == QColor(color).name()
                        for pixel in pixels
                    ))

    def test_types_have_distinct_shapes(self):
        images = [
            participant_icon(kind, "#2E7D32")
            .pixmap(24, 36).toImage()
            for kind in (0, 1, 2)
        ]

        self.assertNotEqual(images[0], images[1])
        self.assertNotEqual(images[0], images[2])
        self.assertNotEqual(images[1], images[2])

    def test_status_colors_are_distinct(self):
        for kind in (0, 1, 2):
            images = [
                participant_icon(kind, color)
                .pixmap(24, 36).toImage()
                for color in ("#2E7D32", "#D32F2F", "#F57C00")
            ]

            self.assertNotEqual(images[0], images[1])
            self.assertNotEqual(images[0], images[2])
            self.assertNotEqual(images[1], images[2])


if __name__ == "__main__":
    unittest.main()
