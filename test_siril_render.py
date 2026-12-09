# From the distribution folder: python -m pytest -q
# The native HDR test skips if Siril CLI or SciPy is unavailable.
# Copyright (C) 2026 midj38 <121669264+midj38@users.noreply.github.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
"""Verify the Siril version gate and native HDR export."""

import json
from subprocess import CompletedProcess
from unittest.mock import patch

import numpy as np
import pytest
import tifffile
from PIL import Image

from siril_workflow.siril_render import check_siril_version, effective_stretch, find_siril, main, parse_args, read_fits, save_export


@pytest.mark.parametrize('shape', [(7, 11), (7, 11, 3)])
def test_fits_export_preserves_pixels_and_orientation(tmp_path, shape):
    """Write a float32 FITS without changing pixels, row order, or an existing file."""
    pixels = np.linspace(0.01, 0.85, np.prod(shape), dtype=np.float32).reshape(shape)
    path = tmp_path / 'rendu.fits'
    save_export(path, pixels, np.dtype('uint16'))
    actual, header = read_fits(path)
    np.testing.assert_array_equal(actual, pixels)
    assert header['BITPIX'] == -32
    assert header['ROWORDER'] == 'TOP-DOWN'
    with pytest.raises(FileExistsError):
        save_export(path, pixels, np.dtype('uint16'))


def test_automatic_stretch_adapts_to_linear_signal():
    """Keep the CLI default while choosing different auto strengths for different signals."""
    weak = np.full((100, 100), 0.01, np.float32)
    weak[:4] = 0.015
    weak[0] = 0.45
    stronger = weak.copy()
    stronger[1:4] = 0.13
    assert parse_args(['stack.tif', '--state', 'linear']).stretch == 10
    assert parse_args(['stack.tif', '--state', 'linear', '--stretch', 'auto']).stretch == 'auto'
    assert 2 <= effective_stretch(stronger, 'linear', 'auto', 0.01) < effective_stretch(weak, 'linear', 'auto', 0.01) <= 60
    assert effective_stretch(weak, 'stretched', 'auto', 0.01) == 0


@pytest.mark.parametrize(('mode', 'expected', 'background', 'degree'), [
    ('Default', 10, '0 - Off', 0), ('Automatic', 'auto', '1 - Linear gradient', 1),
    ('Manual', 27.5, '2 - Curved gradient', 2), ('Off', 0, '0', 0),
])
def test_gui_render_settings_use_shared_cli_options(tmp_path, mode, expected, background, degree):
    """Send GUI stretch settings and background labels to the existing CLI parser."""
    pytest.importorskip('tkinter')
    from siril_workflow.siril_gui import FormParser, render_arguments

    values = {'primary': 'stack.tif', 'state': 'linear', 'format': 'fits', 'mode': 'Single stack',
              'stretch_mode': mode, 'stretch': '27.5', 'calibration': 'none', 'siril': '', 'ini': '',
              'denoise': '0.25', 'background': background, 'crop': '', 'sky_target': '0.045'}
    options = parse_args(render_arguments(values, tmp_path / 'trial'), parser_class=FormParser)
    assert options.stretch == expected
    assert options.format == 'fits'
    assert options.denoise == 0.25
    assert options.background == degree


def test_gui_preview_wheel_keeps_the_point_under_the_pointer():
    """Zoom in and out at an off-center point, then restore the full preview."""
    tk = pytest.importorskip('tkinter')
    from siril_workflow.siril_gui import RendererWindow

    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f'Tk display unavailable: {error}')
    try:
        window = RendererWindow(root)
        root.update()
        canvas = window.canvas
        window.preview = Image.new('RGB', (2400, 1000), 'navy'), True
        window.redraw_preview()
        left, top, scale = window.fitted_preview_view()
        x, y = round(left + 720 * scale), round(top + 420 * scale)
        expected = (x - left) / scale, (y - top) / scale
        for delta in (120, 120, -120):
            canvas.event_generate('<MouseWheel>', x=x, y=y, delta=delta)
            zoom_left, zoom_top, zoom_scale = window.preview_view
            assert ((x - zoom_left) / zoom_scale, (y - zoom_top) / zoom_scale) == pytest.approx(expected)
            assert window.photo.width() <= canvas.winfo_width()
            assert window.photo.height() <= canvas.winfo_height()

        for sequence in ('<ButtonPress-1>', '<ButtonRelease-1>') * 2:
            canvas.event_generate(sequence, x=x, y=y)
        assert window.preview_view is None
    finally:
        root.destroy()


@pytest.mark.parametrize(('payload', 'code', 'expected'), [
    (b'siril 1.4.5\n', 0, '1.4.5'),
    ('siril 1.4.12\r\n'.encode('utf-16'), 0, '1.4.12'),
    (b'siril 1.4.4', 0, 'too old'),
    (b'siril 1.5.0-beta', 0, 'Could not verify'),
    (b'missing output', 0, 'Could not verify'),
    (b'siril 1.4.5', 1, 'Could not verify'),
])
def test_siril_version(payload, code, expected):
    """Accept supported stable versions and reject unverified executables."""
    with patch('siril_workflow.siril_render.subprocess.run', return_value=CompletedProcess([], code, payload)):
        if expected[0].isdigit():
            assert check_siril_version('siril-cli') == expected
        else:
            with pytest.raises(RuntimeError, match=expected):
                check_siril_version('siril-cli')


@pytest.mark.parametrize('import_mask', [False, True])
def test_hdr_exports_jpeg_and_preserves_the_long_exposure(tmp_path, import_mask):
    """Run real PixelMath with an automatic or imported mask and verify its output."""
    pytest.importorskip('scipy')
    try:
        executable = find_siril()
    except ValueError as error:
        pytest.skip(str(error))
    rows, columns = np.ogrid[:240, :240]
    signal = np.zeros((240, 240), np.float32)
    for row in range(24, 220, 38):
        for column in range(24, 220, 38):
            amplitude = 1.4 if (row, column) == (100, 100) else 0.08
            signal += amplitude * np.exp(-((rows - row)**2 + (columns - column)**2) / 9)
    long_pixels = np.minimum(0.95, signal + np.float32(0.004))
    short_pixels = signal / 4 + np.float32(0.003)
    long_path, short_path = tmp_path / 'long.tif', tmp_path / 'short.tif'
    tifffile.imwrite(long_path, long_pixels)
    tifffile.imwrite(short_path, short_pixels)
    output = tmp_path / 'result'
    mask_args = []
    if import_mask:
        mask = Image.new('L', (240, 240))
        mask.paste(255, (94, 94, 107, 107))
        path = tmp_path / 'painted.png'
        mask.save(path)
        mask_args = ['--no-auto-mask', '--mask', str(path)]
    assert main([str(long_path), '--short', str(short_path), '--state', 'linear', '--short-state', 'linear',
                 '--aligned', '--saturation', '0.94', '--siril', str(executable), '--output', str(output),
                 '--format', 'jpg', *mask_args]) == 0
    audit = json.loads((output / 'hdr.json').read_text())
    assert audit['outside_mask_identical']
    assert audit['mask_fraction'] > 0
    master, _ = read_fits(output / audit['master'])
    assert master[100, 100] > long_pixels[100, 100]
    assert np.array_equal(master[:80], long_pixels[:80])
    with Image.open(output / 'essai_01/apercu.png') as preview:
        assert preview.size == (480, 240)
    with Image.open(output / 'essai_01/rendu.jpg') as jpeg:
        assert jpeg.size == (240, 240)