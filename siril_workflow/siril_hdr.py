# This module is called by siril_render; do not run it directly.
# The runner checks the required Siril CLI version before calling this module.
# From the distribution folder:
# python siril_render.py "long.tif" --state linear --short "short.tif" --short-state linear
# Use --paint-mask to edit the automatic mask, add --no-auto-mask to start
# with an empty mask, or use --mask mask.png to import an existing mask.
# Mask coordinates are relative to the long exposure after any --crop.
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
"""Registration, photometric matching and editable masks for two TIFF stacks."""

import json

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_erosion, gaussian_filter, map_coordinates, maximum_filter

from .siril_render import Siril, read_fits, read_tiff, region, sampled, sky_level, thumbnail, write_fits


def align_stacks(longue, courte, options, directory):
    """Align the short exposure in Siril and verify that the long frame stays unchanged."""
    if longue.ndim != courte.ndim:
        raise ValueError('Both exposures must have the same number of channels.')
    if options.aligned:
        if longue.shape != courte.shape:
            raise ValueError('--aligned requires TIFFs with identical dimensions.')
        return region(longue, options.crop), region(courte, options.crop)
    work = directory / 'recalage'
    work.mkdir()
    cli = Siril(options.executable, work, options.ini)
    shape = tuple(max(a, b) for a, b in zip(longue.shape, courte.shape))
    for index, frame in enumerate((longue, courte), 1):
        if frame.shape == shape:
            padded = frame
        else:
            padded = np.zeros(shape, np.float32)
            padded[:frame.shape[0], :frame.shape[1]] = frame
        write_fits(work / f'poses_{index:05d}.fits', padded)
    del padded
    cli.run('registration', ['setref poses 1', 'register poses -2pass -transf=homography',
            'seqapplyreg poses -framing=current -prefix=reg_'],
            ['reg_poses_00001.fits', 'reg_poses_00002.fits'])
    original = region(longue, options.crop)
    registered_long, _ = read_fits(work / 'reg_poses_00001.fits')
    if not np.array_equal(registered_long[:longue.shape[0], :longue.shape[1]], longue):
        raise RuntimeError('Registration changed the long reference exposure.')
    del registered_long
    registered_short, _ = read_fits(work / 'reg_poses_00002.fits')
    aligned = region(registered_short[:longue.shape[0], :longue.shape[1]], options.crop).copy()
    return original, aligned


def luminance(pixels):
    """Return mean RGB brightness, or the original plane for a monochrome image."""
    return pixels.mean(axis=2) if pixels.ndim == 3 else pixels


def star_measurements(longue, courte, valid):
    """Estimate aperture-flux gains and check registration and gains on common stars."""
    light_long, light_short = luminance(longue), luminance(courte)
    maxima = valid & (light_long == maximum_filter(light_long, size=15))
    candidates = np.flatnonzero(maxima)
    if candidates.size > 2000:
        brightest = np.argpartition(light_long.ravel()[candidates], -2000)[-2000:]
        candidates = candidates[brightest]
    candidates = candidates[np.argsort(light_long.ravel()[candidates])[::-1]]
    grid = np.arange(-14, 15)
    distance = grid[:, None] ** 2 + grid[None, :] ** 2
    aperture = distance <= 8 ** 2
    annulus = (distance >= 11 ** 2) & (distance <= 14 ** 2)
    ratios, points, shifts = [], [], []
    for position in candidates:
        row, column = np.unravel_index(position, light_long.shape)
        if min(row, column, light_long.shape[0] - 1 - row, light_long.shape[1] - 1 - column) < 14:
            continue
        area = np.s_[row - 14:row + 15, column - 14:column + 15]
        if not valid[area].all() or max(np.max(longue[area]), np.max(courte[area])) >= 0.98:
            continue
        fluxes, centroids = [], []
        for light, rgb in ((light_long, longue), (light_short, courte)):
            patch = light[area]
            sky = np.median(patch[annulus])
            noise = 1.4826 * np.median(np.abs(patch[annulus] - sky))
            peak = patch[aperture].max() - sky
            if peak <= max(9 * noise, 1e-5) or patch[distance > 8 ** 2].max() > sky + 0.8 * peak:
                break
            weights = np.maximum(patch - sky - 2 * noise, 0) * aperture
            centroids.append(np.array([(weights * grid).sum(), (weights * grid[:, None]).sum()]) / weights.sum())
            colors = rgb[area]
            fluxes.append((colors[aperture] - np.median(colors[annulus], axis=0)).sum(axis=0))
        if len(fluxes) == 2 and np.all(np.asarray(fluxes) > 0):
            points.append(np.array([column, row]) + centroids[0])
            shifts.append(centroids[1] - centroids[0])
            ratios.append(fluxes[0] / fluxes[1])
    if len(ratios) < 12:
        raise ValueError(f'Too few usable stars in common to validate HDR ({len(ratios)}).')
    ratios = np.asarray(ratios)
    shifts = np.asarray(shifts)
    holdout = np.arange(len(ratios)) % 3 == 0
    gain = np.median(ratios[~holdout], axis=0)
    scatter = float(np.max(np.median(np.abs(gain / ratios[holdout] - 1), axis=0)))
    residual = float(np.percentile(np.linalg.norm(shifts, axis=1), 95))
    checks = {'stars': len(ratios), 'residual_p95_px': residual, 'holdout_gain_error': scatter}
    return gain, checks, np.asarray(points), shifts


def quadratic_basis(horizontal, vertical):
    """Build a second-degree distortion basis for normalized image coordinates."""
    return np.stack(np.broadcast_arrays(np.ones_like(horizontal), horizontal, vertical,
                                        horizontal**2, horizontal * vertical, vertical**2), axis=-1)


def refine_registration(courte, points, shifts):
    """Correct small residual distortion only if it improves held-out star positions."""
    height, width = courte.shape[:2]
    horizontal, vertical = (points / [width - 1, height - 1] * 2 - 1).T
    basis = quadratic_basis(horizontal, vertical)
    holdout = np.arange(len(points)) % 3 == 0
    coefficients, _, rank, _ = np.linalg.lstsq(basis[~holdout], shifts[~holdout], rcond=None)
    errors = np.linalg.norm(shifts[holdout] - basis[holdout] @ coefficients, axis=1)
    prior = np.percentile(np.linalg.norm(shifts[holdout], axis=1), 95)
    if rank != 6 or np.percentile(errors, 95) >= min(1.5, 0.85 * prior):
        return courte
    corners = np.linspace(-1, 1, 9)
    if np.abs(quadratic_basis(corners[None, :], corners[:, None]) @ coefficients).max() > 4:
        return courte
    result = np.empty_like(courte)
    horizontal = np.arange(width, dtype=np.float32)[None, :]
    for top in range(0, height, 128):
        vertical = np.arange(top, min(top + 128, height), dtype=np.float32)[:, None]
        delta = quadratic_basis(horizontal / (width - 1) * 2 - 1, vertical / (height - 1) * 2 - 1) @ coefficients
        coordinates = [vertical + delta[..., 1], horizontal + delta[..., 0]]
        if courte.ndim == 2:
            result[top:top + len(vertical)] = map_coordinates(courte, coordinates, order=1)
        else:
            for channel in range(3):
                result[top:top + len(vertical), :, channel] = map_coordinates(courte[..., channel], coordinates, order=1)
    return result


def automatic_mask(longue, expected, valid, saturation, recover_deficit):
    """Feather bright or deficient regions, with zero weight outside usable overlap."""
    peak = longue.max(axis=2) if longue.ndim == 3 else longue
    high = peak >= saturation
    if recover_deficit:
        light_long, light_expected = luminance(longue), luminance(expected)
        bright = light_long >= max(0.004, np.percentile(sampled(light_long), 99.8))
        high |= bright & (light_long < light_expected * 0.80)
    seeds = high & valid
    if not seeds.any():
        return np.zeros(peak.shape, np.float32)
    weight = gaussian_filter(maximum_filter(seeds.astype(np.float32), size=13), sigma=3)
    weight[~valid] = 0
    weight[weight < 0.001] = 0
    return weight


def paint_mask(longue, seed):
    """Edit a full-resolution mask via a scaled Tk preview and return weights in [0, 1]."""
    import tkinter as tk
    from PIL import ImageTk

    root = tk.Tk()
    root.title('Siril HDR | Short-exposure mask')
    screen_limit = min(1050, root.winfo_screenwidth() - 100, root.winfo_screenheight() - 150)
    diagnostic = np.arcsinh(longue * 120) / np.arcsinh(120)
    view = thumbnail(diagnostic, screen_limit).convert('RGB')
    width, height = view.size
    mask = Image.fromarray(np.rint(seed * 255).astype(np.uint8))
    canvas = tk.Canvas(root, width=width, height=height, highlightthickness=0)
    canvas.pack()
    canvas_image = canvas.create_image(0, 0, anchor='nw')
    controls = tk.Frame(root)
    controls.pack(fill='x')
    radius = tk.Scale(controls, label='Brush radius', from_=2, to=150, orient='horizontal')
    radius.set(20)
    radius.pack(side='left')
    erase = tk.BooleanVar(value=False)
    tk.Checkbutton(controls, text='Erase', variable=erase).pack(side='left')
    result = []

    def redraw():
        """Refresh the red overlay without changing the underlying mask."""
        opacity = mask.resize(view.size, Image.Resampling.BILINEAR).point(lambda value: value // 2)
        overlay = Image.composite(Image.new('RGB', view.size, (255, 44, 40)), view, opacity)
        canvas.photo = ImageTk.PhotoImage(overlay)
        canvas.itemconfigure(canvas_image, image=canvas.photo)

    previous = None

    def stroke(event):
        """Map the pointer to source pixels and extend the current brush stroke."""
        nonlocal previous
        scale_x, scale_y = mask.width / width, mask.height / height
        point = (event.x * scale_x, event.y * scale_y)
        brush = max(1, round(radius.get() * (scale_x + scale_y) / 2))
        color = 0 if erase.get() else 255
        draw = ImageDraw.Draw(mask)
        if previous is not None:
            draw.line([previous, point], fill=color, width=brush * 2)
        column, row = point
        draw.ellipse((column - brush, row - brush, column + brush, row + brush), fill=color)
        previous = point
        redraw()

    def release(_event):
        """End the stroke so the next click starts a separate mark."""
        nonlocal previous
        previous = None

    def accept():
        """Commit the edited mask and close the window."""
        result.append(np.asarray(mask, dtype=np.float32) / 255)
        root.destroy()

    def reset():
        """Clear all short-exposure contributions."""
        mask.paste(0, (0, 0, mask.width, mask.height))
        redraw()

    tk.Button(controls, text='Clear all', command=reset).pack(side='left')
    tk.Button(controls, text='Cancel', command=root.destroy).pack(side='right')
    tk.Button(controls, text='Use mask', command=accept).pack(side='right')
    canvas.bind('<Button-1>', stroke)
    canvas.bind('<B1-Motion>', stroke)
    canvas.bind('<ButtonRelease-1>', release)
    redraw()
    root.mainloop()
    if not result:
        raise ValueError('Mask editing canceled.')
    return result[0]


def prepared_hdr(longue, short_path, options, directory):
    """Match the stacks, fuse in native PixelMath and verify the result outside the mask."""
    courte, _ = read_tiff(short_path)
    longue, courte = align_stacks(longue, courte, options, directory)
    valid = binary_erosion(luminance(courte) > 0, iterations=4)
    if not valid.any():
        raise ValueError('The exposures do not overlap in the selected crop.')
    gain, checks, points, shifts = star_measurements(longue, courte, valid)
    initial_residual = checks['residual_p95_px']
    refined = courte
    if 1.5 < initial_residual <= 3 and len(points) >= 30 and not options.aligned:
        refined = refine_registration(courte, points, shifts)
    if refined is not courte:
        courte = refined
        valid = binary_erosion(luminance(courte) > 0, iterations=4)
        gain, checks, _, _ = star_measurements(longue, courte, valid)
    residual = checks['residual_p95_px']
    checks['initial_residual_p95_px'] = initial_residual
    checks['distortion_refined'] = residual != initial_residual
    if residual > 1.5:
        raise ValueError(f'HDR registration is inaccurate: stellar residual P95 is {residual:.2f} px (limit: 1.5 px).')
    if options.hdr_gain is not None:
        gain = np.float32(options.hdr_gain)
    elif options.state == 'linear' and checks['holdout_gain_error'] > 0.35:
        raise ValueError('Held-out stellar flux measurements do not validate the HDR gain.')
    long_sky = sky_level(longue)
    short_sky = np.median(courte[valid][::max(1, int(valid.sum()) // 200000)], axis=0)
    expected = gain * (courte - short_sky) + long_sky
    short_max = courte.max(axis=2) if courte.ndim == 3 else courte
    valid &= (short_max < 0.985) & ((expected.min(axis=2) if expected.ndim == 3 else expected) >= 0)
    if options.mask:
        with Image.open(options.mask) as image:
            if image.size != (longue.shape[1], longue.shape[0]):
                raise ValueError('The mask must match the dimensions of the cropped long exposure.')
            mask = np.asarray(image.convert('L'), dtype=np.float32) / 255
    elif options.auto_mask:
        mask = automatic_mask(longue, expected, valid, options.saturation, options.state == 'linear')
    else:
        mask = np.zeros(valid.shape, np.float32)
    if options.paint_mask:
        mask = gaussian_filter(paint_mask(longue, mask), sigma=2)
    mask[~valid] = 0
    mask[mask < 0.001] = 0
    if not np.any(mask > 0):
        raise ValueError('HDR mask is empty. Adjust --saturation or use --paint-mask or --mask.')
    work = directory / 'fusion'
    work.mkdir()
    Image.fromarray(np.rint(mask * 255).astype(np.uint8)).save(directory / 'masque.png')
    weight = mask[..., None] if longue.ndim == 3 else mask
    expected = np.where(weight > 0, expected, longue)
    scale = max(1, 2 ** int(np.ceil(np.log2(max(float(expected.max()), float(longue.max()), 1)))))
    write_fits(work / 'longue.fits', longue / scale)
    write_fits(work / 'courte.fits', expected / scale)
    write_fits(work / 'masque.fits', np.broadcast_to(weight, longue.shape))
    cli = Siril(options.executable, work, options.ini)
    cli.run('pixelmath', ['pm "$longue$ + $masque$ * ($courte$ - $longue$)" -nosum', 'save fusion'], ['fusion.fits'])
    fused, _ = read_fits(work / 'fusion.fits')
    fused *= scale
    if not np.array_equal(fused[mask == 0], longue[mask == 0]):
        raise RuntimeError('PixelMath changed the long exposure outside the mask.')
    if not np.allclose(fused, longue + weight * (expected - longue), atol=2e-7, rtol=2e-6):
        raise RuntimeError('PixelMath did not preserve the expected range or blend weights.')
    master = 'master_HDR_lineaire.fits' if options.state == 'linear' else 'fusion_visuelle.fits'
    write_fits(directory / master, fused)
    checks.update({'gain': np.asarray(gain).tolist(), 'gain_manual': options.hdr_gain is not None,
                   'mask_fraction': float(np.mean(mask > 0)), 'overlap_fraction': float(np.mean(valid)),
                   'outside_mask_identical': True, 'pixelmath_scale': scale, 'master': master})
    (directory / 'hdr.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
    summary = f'HDR: {checks["stars"]} stars, P95 residual {checks["residual_p95_px"]:.2f} px'
    print(f'{summary}, mask coverage {checks["mask_fraction"]:.2%}.', flush=True)
    return fused