# Requires Siril CLI 1.4.5 or newer; the workflow was tested with 1.4.5.
# From the distribution folder: python siril_render.py "long.tif" --state linear --show
# HDR: add --short "short.tif" --short-state linear --paint-mask.
# To compare trials from the same input, use --loop --show.
# Options: python siril_render.py --help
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
"""Render stacked TIFF images with native Siril and export previewable trials."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import tifffile
from astropy.io import fits
from PIL import Image

MIN_SIRIL_VERSION = (1, 4, 5)
MIN_SIRIL_VERSION_TEXT = '.'.join(map(str, MIN_SIRIL_VERSION))
DEFAULT_STRETCH = 10.0
EXPORT_FORMATS = ('tif', 'jpg', 'fits')


def find_siril(explicit=None):
    """Resolve an explicit, bundled or installed Siril CLI executable."""
    root = Path(__file__).resolve().parents[1]
    bundled = sorted(root.glob('.tools/siril-*/siril/bin/siril-cli.exe'), reverse=True)
    if explicit:
        candidates = [explicit, shutil.which(str(explicit))]
    else:
        candidates = [os.getenv('SIRIL_CLI'), *bundled, shutil.which('siril-cli'),
                      Path(os.getenv('ProgramFiles', 'C:/Program Files')) / 'Siril/bin/siril-cli.exe']
    for candidate in filter(None, candidates):
        path = Path(candidate).expanduser().resolve()
        if path.is_file():
            return path
    raise ValueError('Siril CLI not found. Use --siril or set SIRIL_CLI.')


def check_siril_version(executable):
    """Return the installed stable version or fail before processing any image."""
    try:
        result = subprocess.run([str(executable), '--version'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f'Siril CLI did not respond to --version: {executable}') from error
    match = re.search(r'^\s*siril\s+(\d+)\.(\d+)\.(\d+)(?=\s|$)', decode_log(result.stdout),
                      re.IGNORECASE | re.MULTILINE)
    if result.returncode or match is None:
        raise RuntimeError(f'Could not verify a stable Siril CLI version at {executable}. '
                           f'Install Siril {MIN_SIRIL_VERSION_TEXT} or newer.')
    version = '.'.join(match.groups())
    if tuple(map(int, match.groups())) < MIN_SIRIL_VERSION:
        raise RuntimeError(f'Siril CLI {version} is too old. '
                           f'Version {MIN_SIRIL_VERSION_TEXT} or newer is required.')
    return version


class Siril:
    """Run Siril scripts in a dedicated directory with a private configuration."""

    def __init__(self, executable, directory, initfile=None):
        """Copy the optional Siril settings without modifying the original file."""
        self.executable = executable
        self.directory = directory
        self.config = directory / 'siril.ini'
        if initfile:
            shutil.copyfile(initfile, self.config)
        else:
            self.config.write_text('[misc]\n', encoding='ascii')

    def run(self, name, commands, expected=(), online=False):
        """Keep the script and CLI log, and fail if Siril or a required output is missing."""
        script = self.directory / f'{name}.ssf'
        log = self.directory / f'{name}.log'
        with script.open('x', encoding='utf-8') as stream:
            stream.write('\n'.join([f'requires {MIN_SIRIL_VERSION_TEXT}', 'setext fits', 'set32bits',
                                    'setcpu 4', *commands, '']))
        argv = [str(self.executable), '-i', str(self.config), '-d', str(self.directory), '-s', str(script)]
        if not online:
            argv.append('-o')
        with log.open('xb') as stream:
            result = subprocess.run(argv, cwd=self.directory, stdout=stream, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        text = decode_log(log.read_bytes())
        failed = any(marker in text.lower() for marker in ('script execution failed', 'error in line', 'erreur ligne'))
        if result.returncode or failed or any(not (self.directory / filename).is_file() for filename in expected):
            raise RuntimeError(f'Siril stage {name} failed (exit code {result.returncode}). Log: {log}')
        return text


def decode_log(data):
    """Decode both UTF-8 and the UTF-16 logs emitted by some Windows builds."""
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', errors='replace')
    if b'\x00' in data[:128]:
        return data.decode('utf-16-le', errors='replace')
    return data.decode('utf-8', errors='replace')


def write_fits(destination, pixels):
    """Write a new float32 FITS, marking row order and storing RGB planes first."""
    data = np.moveaxis(pixels, -1, 0) if pixels.ndim == 3 else pixels
    header = fits.Header({'ROWORDER': 'TOP-DOWN'})
    fits.writeto(destination, data.astype(np.float32, copy=False), header=header)


def read_fits(path):
    """Read finite FITS samples in top-down display order, returning pixels and header."""
    data, header = fits.getdata(path, header=True, memmap=False)
    pixels = np.moveaxis(data, 0, -1) if data.ndim == 3 else data
    if header.get('ROWORDER', 'BOTTOM-UP').strip().upper() == 'BOTTOM-UP':
        pixels = pixels[::-1]
    if not np.isfinite(pixels).all():
        raise ValueError(f'Invalid pixels in {path.name}.')
    return pixels.astype(np.float32, copy=False), header


def read_tiff(path):
    """Read a mono/RGB TIFF and return normalized float32 pixels and its original dtype."""
    with tifffile.TiffFile(path) as stream:
        series = stream.series[0]
        orientation = series.pages[0].tags.get('Orientation')
        if orientation and orientation.value != 1:
            raise ValueError(f'Unsupported TIFF orientation: {path.name}.')
        if len(stream.series) != 1 or series.axes not in ('YX', 'YXS', 'SYX'):
            raise ValueError(f'Expected a single monochrome or RGB TIFF image: {path.name}.')
        source = series.asarray()
        if series.axes == 'SYX':
            source = np.moveaxis(source, 0, -1)
    if source.ndim == 3 and source.shape[-1] != 3:
        raise ValueError('Only monochrome and RGB TIFF images without alpha are supported.')
    dtype = source.dtype
    if (dtype.kind, dtype.itemsize) not in {('u', 2), ('u', 4), ('f', 4)}:
        raise ValueError(f'Expected a uint16, uint32 or float32 TIFF, got {dtype}.')
    if dtype.kind == 'u':
        pixels = (source.astype(np.float64) / np.iinfo(dtype).max).astype(np.float32)
    else:
        pixels = source.astype(np.float32, copy=False)
    if not np.isfinite(pixels).all() or pixels.min() < 0 or pixels.max() > 1:
        raise ValueError(f'{path.name}: invalid pixels or values outside [0, 1]. No automatic clipping was applied.')
    return pixels, dtype


def sha256(path):
    """Hash a file in chunks so even large stacks can be checked without loading them."""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def unit(value):
    """Parse a CLI number in the closed interval [0, 1]."""
    number = float(value)
    if not 0 <= number <= 1:
        raise argparse.ArgumentTypeError('Expected a value between 0 and 1.')
    return number


def positive(value):
    """Parse a finite, strictly positive CLI number."""
    number = float(value)
    if not np.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('Expected a finite positive value.')
    return number


def region(pixels, box):
    """Return the requested top-left XYWH crop, or the full array if omitted."""
    if box is None:
        return pixels
    left, top, width, height = box
    if min(left, top) < 0 or min(width, height) <= 0 or (left + width > pixels.shape[1]
                                                        or top + height > pixels.shape[0]):
        raise ValueError(f'Rectangle {box} extends outside the image {pixels.shape[:2][::-1]}.')
    return pixels[top:top + height, left:left + width]


def sampled(pixels):
    """Return a strided view for inexpensive estimates on large images."""
    stride = max(1, max(pixels.shape[:2]) // 1100)
    return pixels[::stride, ::stride]


def sky_level(pixels, box=None):
    """Estimate the sky per channel in a selected box or from the darkest tiles."""
    if box:
        patch = sampled(region(pixels, box))
        return np.median(patch.reshape((-1, 3) if patch.ndim == 3 else -1), axis=0)
    sample = sampled(pixels)
    levels = []
    for rows in np.array_split(sample, 6, axis=0):
        for patch in np.array_split(rows, 6, axis=1):
            if patch.size:
                levels.append(np.median(patch.reshape((-1, 3) if patch.ndim == 3 else -1), axis=0))
    levels = np.asarray(levels)
    brightness = levels.mean(axis=1) if pixels.ndim == 3 else levels
    return np.median(levels[np.argsort(brightness)[:max(1, len(levels) // 3)]], axis=0)


def stretch_value(value):
    """Parse automatic mode or a finite, non-negative asinh strength."""
    if value.lower() == 'auto':
        return 'auto'
    try:
        strength = float(value)
    except ValueError:
        strength = -1
    if not np.isfinite(strength) or strength < 0:
        raise argparse.ArgumentTypeError('Expected auto or a finite, non-negative strength.')
    return strength


def effective_stretch(pixels, state, setting, reference):
    """Choose a bounded asinh strength from the signal above the sky pedestal."""
    if state != 'linear':
        return 0.0
    if setting != 'auto':
        return setting
    sample = sampled(pixels)
    luminance = sample.mean(axis=2) if sample.ndim == 3 else sample
    sky = sky_level(pixels) if reference is None else reference
    above = np.maximum(luminance - float(np.mean(sky)), 0)
    shoulder, white = np.percentile(above, [98, 99.95])
    if shoulder <= 1e-6:
        return DEFAULT_STRETCH
    fraction = shoulder / max(white, 0.004)
    low, high = 2.0, 60.0
    for _ in range(20):
        middle = (low + high) / 2
        if np.arcsinh(fraction * middle) / np.arcsinh(middle) < 0.20:
            low = middle
        else:
            high = middle
    return round((low + high) / 2, 2)


def tone_map(pixels, state, stretch, target, reference):
    """Map linear luminance with asinh and a common RGB gain bounded by the gamut.

    Use an optional sky reference to remove additive color offsets. For an
    already stretched image, leave the tone curve unchanged.
    """
    if state != 'linear' or stretch == 0:
        if reference is None:
            return np.clip(pixels, 0, 1)
        values = pixels - reference + np.mean(reference)
        lower = values.min(axis=-1) if pixels.ndim == 3 else values
        upper = values.max(axis=-1) if pixels.ndim == 3 else values
        span = np.maximum(1, upper - lower)
        shift = np.minimum(np.maximum(-lower, 0), 1 - upper)
        if pixels.ndim == 3:
            span, shift = span[..., None], shift[..., None]
        return np.clip((values + shift) / span, 0, 1)
    sky = sky_level(pixels) if reference is None else reference
    pedestal = float(np.mean(sky))
    channels = pixels.ndim == 3
    luminance = pixels.mean(axis=2) if channels else pixels
    above = np.maximum(luminance - pedestal, 0)
    white = max(float(np.percentile(sampled(above), 99.95)), 0.004)
    scale = max(white / max(stretch, 1e-6), 0.00001)
    gain = (0.82 - target) / np.arcsinh(white / scale)
    signal = pixels - (sky if reference is not None else pedestal)
    factor = np.empty_like(above)
    np.divide(gain * np.arcsinh(above / scale), above, out=factor, where=above > 0)
    factor[above == 0] = target / max(pedestal, 1e-6)
    if channels:
        high, low = signal.max(axis=2), signal.min(axis=2)
    else:
        high = low = signal
    factor = np.minimum(factor, (1 - target - 1e-6) / np.maximum(high, 1e-7))
    factor = np.minimum(factor, max(target - 1e-6, 0) / np.maximum(-low, 1e-7))
    return np.clip(target + signal * (factor[..., None] if channels else factor), 0, 1)


def image8(pixels):
    """Convert normalized samples to 8-bit pixels for display or JPEG export."""
    return Image.fromarray(np.rint(np.clip(pixels, 0, 1) * 255).astype(np.uint8))


def thumbnail(pixels, limit=1200):
    """Produce a proportional thumbnail without applying an additional stretch."""
    stride = max(1, max(pixels.shape[:2]) // limit)
    image = image8(pixels[::stride, ::stride])
    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    return image


def save_export(path, pixels, dtype):
    """Write a new TIFF, full-resolution JPEG, or float32 FITS."""
    def open_exclusively(filename, flags):
        """Keep the stream in write mode for Astropy while refusing existing files."""
        return os.open(filename, flags | os.O_EXCL)

    with open(path, 'wb', opener=open_exclusively) as stream:
        if path.suffix == '.fits':
            write_fits(stream, pixels)
        elif path.suffix == '.tif':
            if dtype.kind == 'u':
                data = np.rint(pixels.astype(np.float64) * np.iinfo(dtype).max).astype(dtype)
            else:
                data = pixels.astype(np.float32, copy=False)
            tifffile.imwrite(stream, data, photometric='rgb' if data.ndim == 3 else 'minisblack',
                             compression='deflate')
        else:
            image8(pixels).save(stream, format='JPEG', quality=95, subsampling=0)


def script_option(key, value):
    """Quote a single profile argument without allowing script delimiters."""
    if not value or any(character in value for character in '"\r\n'):
        raise ValueError(f'Invalid value for {key}.')
    return f'"-{key}={value}"'


def calibrate_spcc(cli, pixels, options):
    """Verify profile names, plate-solve, and apply Siril SPCC to a linear RGB image."""
    center, focal, pixel_size = options.solve_center, options.focal, options.pixel_size
    if pixels.ndim != 3 or not all((center, focal, pixel_size, options.sensor)):
        raise ValueError('SPCC requires RGB input, --solve-center RA DEC, --focal, --pixel-size and --sensor.')
    if not 0 <= center[0] < 360 or not -90 <= center[1] <= 90:
        raise ValueError('SPCC coordinates are out of range (RA and DEC in degrees).')
    profiles = {'oscsensor': options.sensor, 'oscfilter': options.osc_filter,
                'osclpf': options.lowpass, 'whiteref': options.white_ref}
    listing_commands = [f'spcc_list {key}' for key in profiles]
    profile_args = ' '.join(script_option(key, value) for key, value in profiles.items())
    listing = cli.run('spcc_profiles', listing_commands, online=True)
    choices = listing.splitlines()
    for value in profiles.values():
        if not any(line.removeprefix('log: ').strip() == value for line in choices):
            raise ValueError(f'SPCC profile not found: {value}. See spcc_profiles.log.')
    write_fits(cli.directory / 'calibration_input.fits', pixels)
    cli.run('calibration', [*listing_commands, 'load calibration_input.fits',
            f'platesolve {center[0]},{center[1]} -force -focal={focal} -pixelsize={pixel_size} '
            '-noflip -downscale -catalog=gaia -limitmag=12',
            f'spcc {profile_args} -limitmag=11', 'save calibrated'], ['calibrated.fits'], online=True)
    calibrated, header = read_fits(cli.directory / 'calibrated.fits')
    if calibrated.shape != pixels.shape or not str(header.get('CTYPE1', '')).startswith('RA---'):
        raise RuntimeError('The SPCC output has unexpected dimensions or is missing a WCS solution.')
    return calibrated


def render_iteration(base, dtype, options, directory):
    """Render one independent trial and save its preview, settings and Siril logs."""
    cli = Siril(options.executable, directory, options.ini)
    pixels = base
    native = []
    if options.background:
        native.extend([f'subsky {options.background}', 'save flat'])
    if options.denoise:
        native.extend(['denoise -nocosmetic', 'save filtered'])
    if native:
        write_fits(directory / 'input.fits', pixels)
        expected = ['filtered.fits'] if options.denoise else ['flat.fits']
        if options.denoise and options.background:
            expected.append('flat.fits')
        cli.run('pretreatment', ['load input.fits', *native], expected)
        if options.background:
            pixels, _ = read_fits(directory / 'flat.fits')
        if options.denoise:
            filtered, _ = read_fits(directory / 'filtered.fits')
            pixels = pixels + np.float32(options.denoise) * (filtered - pixels)
    if options.calibration == 'spcc':
        if options.state != 'linear':
            raise ValueError('SPCC requires input declared as linear.')
        pixels = calibrate_spcc(cli, pixels, options)
    reference = sky_level(pixels, options.sky_box) if options.calibration == 'sky' else None
    applied_stretch = effective_stretch(pixels, options.state, options.stretch, reference)
    final = tone_map(pixels, options.state, applied_stretch, options.sky_target, reference)
    output = directory / f'rendu.{options.format}'
    save_export(output, final, dtype)
    before = thumbnail(base)
    after = thumbnail(final)
    panel = Image.new('RGB', (before.width + after.width, before.height))
    panel.paste(before, (0, 0))
    panel.paste(after, (before.width, 0))
    panel.save(directory / 'apercu.png')
    report = {key: getattr(options, key) for key in ('state', 'format', 'stretch', 'denoise', 'background',
              'calibration', 'sky_box', 'sky_target', 'solve_center', 'focal', 'pixel_size', 'sensor',
              'osc_filter', 'lowpass', 'white_ref')}
    report.update({'shape': final.shape, 'dtype_tiff': str(dtype), 'output': output.name,
                   'output_dtype': {'tif': str(dtype), 'jpg': 'uint8', 'fits': 'float32'}[options.format],
                   'stretch_applied': applied_stretch,
                   'black_fraction': float(np.mean(final == 0)), 'white_fraction': float(np.mean(final == 1)),
                   'sky_reference': None if reference is None else np.asarray(reference).tolist()})
    (directory / 'rendu.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if options.show:
        if hasattr(os, 'startfile'):
            os.startfile(directory / 'apercu.png')
        else:
            panel.show()
    print(f'Render: {output}\nPreview: {directory / "apercu.png"}', flush=True)


def parse_args(argv=None, parser_class=argparse.ArgumentParser):
    """Parse the command line and reject incompatible image states and HDR options."""
    parser = parser_class(description=__doc__, epilog=f'Requires Siril CLI {MIN_SIRIL_VERSION_TEXT} or newer. '
                          'Open the desktop interface with --gui [--siril PATH].')
    parser.add_argument('longue', type=Path, metavar='LONG_TIFF', help='Primary TIFF or long exposure for HDR')
    parser.add_argument('--state', choices=('linear', 'stretched', 'unknown'), required=True)
    parser.add_argument('--short', type=Path, metavar='SHORT_TIFF', help='Short-exposure TIFF of the same field')
    parser.add_argument('--short-state', choices=('linear', 'stretched', 'unknown'))
    parser.add_argument('--aligned', action='store_true', help='Both TIFFs are already aligned pixel for pixel')
    parser.add_argument('--auto-mask', action=argparse.BooleanOptionalAction, default=True,
                        help='Build a mask from highlights in the long exposure (on by default)')
    parser.add_argument('--mask', type=Path, help='Grayscale mask with the same dimensions as the cropped long exposure')
    parser.add_argument('--paint-mask', action='store_true', help='Open a window to paint or edit the mask')
    parser.add_argument('--saturation', type=unit, default=0.985, help='Absolute highlight threshold for the long exposure')
    parser.add_argument('--hdr-gain', type=positive, help='Use this short-exposure gain instead of the measured gain')
    parser.add_argument('--output', type=Path, help='New output directory; existing directories are never replaced')
    parser.add_argument('--siril', help='Path to siril-cli')
    parser.add_argument('--ini', type=Path, help='Siril configuration to copy to the work directory')
    parser.add_argument('--format', choices=EXPORT_FORMATS, default='tif')
    parser.add_argument('--crop', nargs=4, type=int, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'))
    parser.add_argument('--stretch', type=stretch_value, default=DEFAULT_STRETCH,
                        help=f'Asinh strength: auto or a number (default: {DEFAULT_STRETCH:g}; 0 disables it)')
    parser.add_argument('--denoise', type=unit, default=0, help='Blend with the NL-Bayes result, from 0 to 1')
    parser.add_argument('--background', type=int, choices=(0, 1, 2), default=0, help='Siril subsky degree (0 disables it)')
    parser.add_argument('--calibration', choices=('none', 'sky', 'spcc'), default='none')
    parser.add_argument('--sky-box', type=int, nargs=4, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'), help='Sky sample box in the crop')
    parser.add_argument('--sky-target', type=unit, default=0.045)
    parser.add_argument('--solve-center', nargs=2, type=float, metavar=('RA_DEG', 'DEC_DEG'))
    parser.add_argument('--focal', type=positive, help='Focal length in mm for SPCC')
    parser.add_argument('--pixel-size', type=positive, help='Pixel size in micrometers for SPCC')
    parser.add_argument('--sensor', help='Exact Siril OSC sensor profile name')
    parser.add_argument('--osc-filter', default='No filter')
    parser.add_argument('--lowpass', default='Full spectrum (no filter)')
    parser.add_argument('--white-ref', default='Star, type G2(v)')
    parser.add_argument('--show', action='store_true', help='Automatically open each preview')
    parser.add_argument('--loop', action='store_true', help='Retry rendering and calibration from the same base image')
    options = parser.parse_args(argv)
    if not 0 < options.sky_target < 0.8:
        parser.error('The sky target must be strictly between 0 and 0.8.')
    if options.short and (options.state == 'unknown' or options.short_state != options.state):
        parser.error('HDR requires two exposures both declared linear or both already stretched.')
    if not options.short and (options.short_state or options.aligned or options.mask or options.paint_mask or options.hdr_gain):
        parser.error('Fusion options require --short.')
    if options.short and not (options.auto_mask or options.mask or options.paint_mask):
        parser.error('HDR requires an automatic, painted or imported mask.')
    if options.calibration == 'spcc' and options.state != 'linear':
        parser.error('SPCC requires input declared as linear.')
    return options


def next_iteration(options):
    """Ask for the next trial settings; a blank line or EOF ends the loop."""
    while True:
        print(f'Current trial: denoise={options.denoise}, stretch={options.stretch}, calibration={options.calibration}')
        try:
            values = input('Next trial: <denoise> <stretch> <none|sky|spcc>. Press Enter to finish: ').split()
        except EOFError:
            return False
        if not values:
            return False
        try:
            amount, stretch, calibration = values
            amount, stretch = unit(amount), stretch_value(stretch)
            if calibration not in ('none', 'sky', 'spcc'):
                raise ValueError
        except (ValueError, argparse.ArgumentTypeError):
            print('Enter all three settings, for example: 0.2 10 sky.')
            continue
        options.denoise, options.stretch, options.calibration = amount, stretch, calibration
        return True


def main(argv=None):
    """Prepare a single stack or HDR base and export one or more previewable trials."""
    arguments = sys.argv[1:] if argv is None else argv
    if arguments and arguments[0] == '--gui':
        parser = argparse.ArgumentParser(prog=f'{Path(sys.argv[0]).name} --gui', description='Open the desktop interface.')
        parser.add_argument('--siril', help='Preselect the Siril CLI executable')
        gui_options = parser.parse_args(arguments[1:])
        try:
            from .siril_gui import launch

            launch(gui_options.siril)
        except (ImportError, RuntimeError) as error:
            print(f'Could not open the desktop interface: {error}', file=sys.stderr)
            return 1
        return 0
    options = parse_args(arguments)
    try:
        options.executable = find_siril(options.siril)
        siril_version = check_siril_version(options.executable)
        source = options.longue.resolve(strict=True)
        output = (options.output or source.with_name(f'{source.stem}_rendu')).resolve()
        base, dtype = read_tiff(source)
        short = options.short.resolve(strict=True) if options.short else None
        if source == short:
            raise ValueError('The long and short exposures must be different files.')
        sources = {path: sha256(path) for path in (source, short) if path is not None}
        output.mkdir(parents=True)
        report = {'sources': [{'path': str(path), 'sha256': digest} for path, digest in sources.items()], 'crop': options.crop,
                  'siril': str(options.executable), 'siril_version': siril_version}
        (output / 'sources.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        if short is None:
            base = region(base, options.crop)
        else:
            from .siril_hdr import prepared_hdr

            base = prepared_hdr(base, short, options, output)
            dtype = np.dtype('float32')
        if options.state == 'unknown':
            thumbnail(base).save(output / 'diagnostic.png')
            print(f'Diagnostic: {output / "diagnostic.png"}. Choose linear or stretched before rendering.')
            return 0
        attempt = 1
        rendered = False
        while True:
            directory = output / f'essai_{attempt:02d}'
            directory.mkdir()
            try:
                render_iteration(base, dtype, options, directory)
                rendered = True
            except (OSError, ValueError, RuntimeError) as error:
                if not options.loop:
                    raise
                print(error, file=sys.stderr)
            if not options.loop or not next_iteration(options):
                break
            attempt += 1
        for path, digest in sources.items():
            if sha256(path) != digest:
                raise RuntimeError(f'The source file has changed: {path}')
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0 if rendered else 1


if __name__ == '__main__':
    raise SystemExit(main())