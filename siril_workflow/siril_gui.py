# Run python siril_render.py --gui from the distribution folder.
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
"""Configure Siril renders and review previews in a Tk desktop window."""

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from .siril_render import DEFAULT_STRETCH, EXPORT_FORMATS, find_siril, parse_args


FIELD_HELP = {
    'mode': 'Render one stack, or blend long and short exposures of the same field for HDR.',
    'primary': 'Select a mono or RGB TIFF. For HDR, select the long exposure here.',
    'state': 'Choose linear for unstretched data or stretched for an existing render. Unknown only previews the source.',
    'short': 'Select the shorter exposure of the same field, with usable detail in the bright regions.',
    'short_state': 'Declare the short exposure as linear or stretched. Both HDR inputs must have the same state.',
    'crop': 'Optional crop in primary-image pixels: left, top, width, height. The origin is the top-left corner.',
    'destination': 'Choose where new render folders are created. Leave blank to save beside the primary TIFF.',
    'format': 'TIFF preserves single-stack sample type. JPEG is 8-bit. FITS exports the final render in 32-bit float.',
    'siril': 'Select Siril CLI 1.4.5 or newer. Leave blank to let the renderer find it.',
    'stretch_mode': f'For linear data: Default uses {DEFAULT_STRETCH:g}; Automatic analyzes the image; '
                    'Manual uses your value; Off skips stretching.',
    'stretch': 'Manual asinh strength. Higher values lift faint signal more relative to highlights. Zero skips stretching.',
    'denoise': 'Blend with the Siril NL-Bayes result: 0 keeps the original pixels; 1 uses the full filtered result.',
    'background': ('Siril subtracts a smooth model of the sky background. 0 leaves the image unchanged; '
                   '1 fits a plane for a simple gradient, such as a brighter horizon; '
                   '2 fits a quadratic surface for a curved gradient. Start with 1, '
                   'and check faint nebulosity after correction. Use 0 if the background is already corrected.'),
    'sky_target': 'Target sky brightness after stretching, on a 0 to 1 scale. Default: 0.045.',
    'calibration': 'None leaves color uncalibrated; sky neutralizes the background; SPCC uses Gaia spectra for linear RGB.',
    'sky_box': 'Optional clean sky sample for sky calibration: left, top, width, height in cropped-image pixels.',
    'aligned': 'Skip registration only if both TIFFs already match pixel for pixel and have the same dimensions.',
    'mask_mode': 'Generate a highlight mask, paint one from scratch, or import a grayscale mask.',
    'paint_mask': 'Open the mask editor to refine the automatic or imported mask before fusion.',
    'mask': 'Import a grayscale mask at the cropped primary-image dimensions. White favors the short exposure.',
    'saturation': 'In automatic mode, long-exposure highlights at or above this 0 to 1 threshold can enter the mask.',
    'hdr_gain': 'Optional multiplier for the short exposure. Leave blank to estimate the gain from common stars.',
    'solve_center': 'Approximate field center for plate solving: right ascension, then declination, in decimal degrees.',
    'focal': 'Use the actual focal length, not its full-frame equivalent. Default: RF-S 18-150 mm at 150 mm.',
    'pixel_size': 'Pixel size in micrometers for plate solving. Default: about 3.72 for a native-resolution Canon EOS R50 stack.',
    'sensor': ('Use an exact OSC profile name listed by Siril. The installed database has no Canon EOS R50 curve; '
               'the default Canon EOS 600D curve is a tested approximation, not an exact R50 calibration.'),
    'osc_filter': 'Enter the exact Siril profile of the external filter, or No filter if none was used.',
    'lowpass': ('For the stock camera preset, use Full spectrum (no filter). '
                'The stock filter is already included in the selected DSLR sensor curve.'),
    'white_ref': 'Enter the exact Siril white-reference profile that SPCC should use.',
    'ini': 'Optional Siril configuration file. The renderer works on a copy and leaves the original unchanged.',
}

TAB_HELP = {
    'Input': 'Choose the TIFFs, their processing state, the output location and the export format.',
    'Rendering': 'Set stretch, denoising, background correction and color calibration.',
    'HDR Mask': 'Choose how the short exposure contributes to bright regions in an HDR blend.',
    'SPCC': 'Enter plate-solving parameters and camera and filter profiles for Gaia color calibration.',
    'Preview': ('Compare the input and the latest render at the same scale. '
                'Scroll over the image to zoom around the pointer. Double-click to fit it again.'),
    'Run Log': 'Read messages and errors from the latest run.',
}


class HoverHelp:
    """Show a small, screen-bounded tooltip while a field label is hovered."""

    def __init__(self, label, text):
        """Attach the tooltip lifecycle to its label or checkbutton."""
        self.label = label
        self.text = text
        self.timer = self.popup = None
        label.bind('<Enter>', self.schedule, add='+')
        for event in ('<Leave>', '<ButtonPress>', '<Unmap>', '<Destroy>'):
            label.bind(event, self.hide, add='+')

    def schedule(self, _event):
        """Wait briefly so labels do not flash while the pointer passes over them."""
        self.hide()
        self.timer = self.label.after(400, self.show)

    def show(self):
        """Display help below its anchor, or above it near the screen edge."""
        self.timer = None
        popup = self.popup = tk.Toplevel(self.label)
        popup.withdraw()
        popup.overrideredirect(True)
        ttk.Label(popup, text=self.text, wraplength=275, justify='left', padding=(8, 6),
                  relief='solid', borderwidth=1).pack()
        popup.update_idletasks()
        left, top, bottom = self.anchor()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        screen_left, screen_top = self.label.winfo_vrootx(), self.label.winfo_vrooty()
        screen_right = screen_left + self.label.winfo_vrootwidth()
        screen_bottom = screen_top + self.label.winfo_vrootheight()
        horizontal = max(screen_left, min(left, screen_right - width))
        vertical = bottom + 4 if bottom + 4 + height <= screen_bottom else max(screen_top, top - height - 4)
        popup.geometry(f'+{horizontal}+{vertical}')
        popup.deiconify()
        popup.lift()

    def anchor(self):
        """Return the field label's left, top and bottom coordinates."""
        top = self.label.winfo_rooty()
        return self.label.winfo_rootx(), top, top + self.label.winfo_height()

    def hide(self, _event=None):
        """Cancel pending help and remove any visible tooltip."""
        if self.timer is not None:
            self.label.after_cancel(self.timer)
            self.timer = None
        if self.popup is not None:
            if self.popup.winfo_exists():
                self.popup.destroy()
            self.popup = None


class TabHoverHelp(HoverHelp):
    """Track the hovered tab within a notebook instead of a standalone widget."""

    def __init__(self, notebook):
        """Listen for pointer movement between tab headers and notebook pages."""
        super().__init__(notebook, '')
        self.target = None
        notebook.bind('<Motion>', self.schedule, add='+')
        notebook.bind('<<NotebookTabChanged>>', self.hide, add='+')

    def schedule(self, event):
        """Start a new tooltip only when the pointer enters a different tab."""
        try:
            target = self.label.index(f'@{event.x},{event.y}')
        except tk.TclError:
            self.hide()
            return
        self.pointer = event.x_root, event.y_root
        if target != self.target:
            super().schedule(event)
            self.target = target
            self.text = TAB_HELP[self.label.tab(target, 'text')]

    def anchor(self):
        """Offset the tooltip from the pointer without covering the hovered tab."""
        horizontal, vertical = self.pointer
        return horizontal + 12, vertical - 14, vertical + 14

    def hide(self, _event=None):
        """Reset the active tab when help is dismissed."""
        super().hide()
        self.target = None


class FormParser(argparse.ArgumentParser):
    """Report the same validation errors as the CLI without exiting Tk."""

    def error(self, message):
        """Send a validation error back to the form."""
        raise ValueError(message)


BACKGROUND_CHOICES = {'0 - Off': '0', '1 - Linear gradient': '1', '2 - Curved gradient': '2'}


def render_arguments(values, output):
    """Translate active desktop settings into CLI arguments."""
    def append(key, split=False):
        """Add a populated flag, splitting coordinate lists into separate arguments."""
        value = values[key].strip()
        if key == 'background':
            value = BACKGROUND_CHOICES.get(value, value)
        if value:
            args.extend(['--' + key.replace('_', '-'), *(value.split() if split else [value])])

    args = [str(Path(values['primary'].strip()).expanduser()), '--output', str(output)]
    for key in ('state', 'format', 'siril', 'ini', 'denoise', 'background', 'calibration'):
        append(key)
    append('crop', split=True)
    if values['state'] == 'linear':
        mode = values['stretch_mode']
        strengths = {'Default': str(DEFAULT_STRETCH), 'Automatic': 'auto', 'Manual': values['stretch'].strip(), 'Off': '0'}
        args.extend(['--stretch', strengths[mode]])
        if mode != 'Off':
            append('sky_target')
    if values['calibration'] == 'sky':
        append('sky_box', split=True)
    if values['calibration'] == 'spcc':
        append('solve_center', split=True)
        for key in ('focal', 'pixel_size', 'sensor', 'osc_filter', 'lowpass', 'white_ref'):
            append(key)
    if values['mode'] == 'HDR blend':
        if not values['short'].strip():
            raise ValueError('Select a short-exposure TIFF for HDR.')
        append('short')
        append('short_state')
        if values['aligned']:
            args.append('--aligned')
        if values['mask_mode'] == 'Automatic':
            append('saturation')
        else:
            args.append('--no-auto-mask')
        if values['mask_mode'] == 'Import image':
            if not values['mask'].strip():
                raise ValueError('Select a mask image to import.')
            append('mask')
        if values['paint_mask'] or values['mask_mode'] == 'Paint from blank':
            args.append('--paint-mask')
        append('hdr_gain')
    return args


class RendererWindow:
    """Manage settings, the asynchronous renderer and its preview."""

    def __init__(self, root, siril=None):
        """Build the settings and preview panes."""
        self.root = root
        self.fields, self.controls = {}, {}
        self.results = queue.Queue()
        self.running = False
        self.output = self.preview = self.photo = None
        self.preview_view = None
        root.title('Siril Renderer')
        root.geometry('1180x710')
        root.minsize(870, 520)
        root.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(root)
        style.configure('Heading.TLabel', font=('Segoe UI', 16, 'bold'))
        style.configure('Render.TButton', padding=(14, 6))

        body = ttk.Frame(root, padding=14)
        body.pack(expand=True, fill='both')
        body.columnconfigure(1, weight=1)
        body.rowconfigure(1, weight=1)
        ttk.Label(body, text='Siril Renderer', style='Heading.TLabel').grid(row=0, column=0, sticky='w', pady=(0, 10))
        self.settings_tabs = ttk.Notebook(body)
        self.settings_tabs.grid(row=1, column=0, sticky='nsew', padx=(0, 12))
        self.viewer = ttk.Notebook(body)
        self.viewer.grid(row=1, column=1, sticky='nsew')
        TabHoverHelp(self.settings_tabs)
        TabHoverHelp(self.viewer)
        self.build_form(siril)

        view = ttk.Frame(self.viewer, padding=8)
        self.viewer.add(view, text='Preview')
        self.canvas = tk.Canvas(view, background='#162022', highlightthickness=0)
        self.canvas.pack(expand=True, fill='both')
        self.canvas.bind('<Configure>', self.redraw_preview)
        for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            self.canvas.bind(sequence, self.zoom_preview)
        self.canvas.bind('<Double-Button-1>', self.fit_preview)
        log_view = ttk.Frame(self.viewer, padding=8)
        self.viewer.add(log_view, text='Run Log')
        self.log = tk.Text(log_view, wrap='word', state='disabled', width=1, height=1,
                           background='#162022', foreground='#e8eeee', padx=10, pady=8)
        scroll = ttk.Scrollbar(log_view, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.log.pack(side='left', expand=True, fill='both')

        actions = ttk.Frame(body)
        actions.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(10, 0))
        self.run_button = ttk.Button(actions, text='Render', style='Render.TButton', command=self.start_render)
        self.run_button.pack(side='right')
        self.open_button = ttk.Button(actions, text='Open Output', command=self.open_output, state='disabled')
        self.open_button.pack(side='right', padx=8)
        self.progress = ttk.Progressbar(actions, length=85, mode='indeterminate')
        self.progress.pack(side='right', padx=8)
        self.status = tk.StringVar(value='Ready')
        ttk.Label(actions, textvariable=self.status, wraplength=470, anchor='w').pack(side='left', fill='x', expand=True)
        self.update_controls()

    def build_form(self, siril):
        """Add file selectors, processing controls and advanced options."""
        source = self.tab('Input')
        tiff = (('TIFF images', '*.tif *.tiff'),)
        self.field(source, 'mode', 'Image mode', choices=('Single stack', 'HDR blend'))
        self.field(source, 'primary', 'Primary TIFF', picker=tiff)
        self.field(source, 'state', 'Primary state', choices=('unknown', 'linear', 'stretched'))
        self.field(source, 'short', 'Short TIFF', picker=tiff)
        self.field(source, 'short_state', 'Short state', choices=('linear', 'stretched'))
        self.field(source, 'crop', 'Crop X Y W H')
        self.field(source, 'destination', 'Output parent', picker='directory')
        self.field(source, 'format', 'Export format', choices=EXPORT_FORMATS)
        self.field(source, 'siril', 'Siril CLI', siril or '', picker=(('Executables', '*.exe'),))

        render = self.tab('Rendering')
        self.field(render, 'stretch_mode', 'Stretch mode', choices=('Default', 'Automatic', 'Manual', 'Off'))
        self.field(render, 'stretch', 'Asinh strength', f'{DEFAULT_STRETCH:g}', step=1)
        self.field(render, 'denoise', 'Denoise blend', '0', step=0.05, maximum=1)
        self.field(render, 'background', 'Background removal (degree)', choices=tuple(BACKGROUND_CHOICES))
        self.field(render, 'sky_target', 'Sky target', '0.045')
        self.field(render, 'calibration', 'Calibration', choices=('none', 'sky', 'spcc'))
        self.field(render, 'sky_box', 'Sky box X Y W H')

        hdr = self.tab('HDR Mask')
        self.field(hdr, 'aligned', 'Inputs already aligned', False)
        self.field(hdr, 'mask_mode', 'Mask source', choices=('Automatic', 'Paint from blank', 'Import image'))
        self.field(hdr, 'paint_mask', 'Retouch selected mask', False)
        self.field(hdr, 'mask', 'Mask image', picker=(('Mask images', '*.png *.tif *.tiff'),))
        self.field(hdr, 'saturation', 'Highlight threshold', '0.985')
        self.field(hdr, 'hdr_gain', 'Short exposure gain')

        calibration = self.tab('SPCC')
        self.field(calibration, 'solve_center', 'RA Dec (degrees)')
        self.field(calibration, 'focal', 'Focal length (mm)', '150')
        self.field(calibration, 'pixel_size', 'Pixel size (um)', '3.72')
        self.field(calibration, 'sensor', 'OSC sensor', 'Canon EOS 600D')
        self.field(calibration, 'osc_filter', 'OSC filter', 'No filter')
        self.field(calibration, 'lowpass', 'Low-pass filter', 'Full spectrum (no filter)')
        self.field(calibration, 'white_ref', 'White reference', 'Star, type G2(v)')
        self.field(calibration, 'ini', 'Siril settings', picker=(('INI files', '*.ini'),))
        ttk.Label(calibration, text='Canon EOS R50 + RF-S 18-150 mm at 150 mm\n'
                        'The 600D sensor curve is an approximation.',
              justify='left').grid(row=calibration.grid_size()[1], column=0, columnspan=3, sticky='w', pady=(8, 0))

    def tab(self, title):
        """Create a page with a flexible input column."""
        page = ttk.Frame(self.settings_tabs, padding=10)
        page.columnconfigure(1, weight=1, minsize=148)
        self.settings_tabs.add(page, text=title)
        return page

    def field(self, page, key, label, default='', choices=(), picker=None, step=None, maximum=1_000_000):
        """Add a text entry, stepper, option list, toggle or file picker."""
        row = page.grid_size()[1]
        if isinstance(default, bool):
            variable = tk.BooleanVar(value=default)
            widget = ttk.Checkbutton(page, text=label, variable=variable)
            widget.grid(row=row, column=0, columnspan=2, sticky='w', pady=4)
            caption = widget
        else:
            caption = ttk.Label(page, text=label)
            caption.grid(row=row, column=0, sticky='w', padx=(0, 8), pady=4)
            variable = tk.StringVar(value=choices[0] if choices else default)
            if choices:
                widget = ttk.Combobox(page, textvariable=variable, values=choices, state='readonly', width=16)
                widget.bind('<<ComboboxSelected>>', self.update_controls)
            elif step is not None:
                widget = ttk.Spinbox(page, textvariable=variable, from_=0, to=maximum, increment=step, width=16)
            else:
                widget = ttk.Entry(page, textvariable=variable, width=16)
            widget.grid(row=row, column=1, sticky='ew', pady=4)
        HoverHelp(caption, FIELD_HELP[key])
        self.fields[key] = variable
        self.controls[key] = [widget]
        if picker:
            button = ttk.Button(page, text='Browse', command=lambda: self.pick(variable, picker))
            button.grid(row=row, column=2, padx=(5, 0))
            self.controls[key].append(button)

    def pick(self, variable, picker):
        """Select a directory or file without clearing the entry on cancellation."""
        path = (filedialog.askdirectory(parent=self.root) if picker == 'directory' else
                filedialog.askopenfilename(parent=self.root, filetypes=[*picker, ('All files', '*')]))
        if path:
            variable.set(path)

    def settings(self):
        """Snapshot the form on the Tk thread."""
        return {key: field.get() for key, field in self.fields.items()}

    def update_controls(self, _event=None):
        """Enable fields relevant to the current mode and image state."""
        values = self.settings()
        hdr = values['mode'] == 'HDR blend'
        linear = values['state'] == 'linear'
        for key, enabled in {
            **dict.fromkeys(('short', 'short_state', 'aligned', 'mask_mode', 'paint_mask', 'hdr_gain'), hdr),
            'mask': hdr and values['mask_mode'] == 'Import image',
            'saturation': hdr and values['mask_mode'] == 'Automatic',
            'stretch_mode': linear, 'stretch': linear and values['stretch_mode'] == 'Manual',
            'sky_target': linear and values['stretch_mode'] != 'Off', 'sky_box': values['calibration'] == 'sky',
            **dict.fromkeys(('solve_center', 'focal', 'pixel_size', 'sensor', 'osc_filter', 'lowpass', 'white_ref'),
                            values['calibration'] == 'spcc'),
        }.items():
            for widget in self.controls[key]:
                widget.state(['!disabled'] if enabled else ['disabled'])

    def start_render(self):
        """Validate the form and start the standalone renderer without blocking Tk."""
        if self.running:
            return
        try:
            values = self.settings()
            source = Path(values['primary'].strip()).expanduser()
            if not source.is_file():
                raise ValueError('Select an existing primary TIFF.')
            parent = Path(values['destination'].strip()).expanduser() if values['destination'].strip() else source.parent
            stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            output = (parent / f'{source.stem}_render_{stamp}').resolve()
            args = render_arguments(values, output)
            options = parse_args(args, parser_class=FormParser)
            if options.short and not options.short.is_file():
                raise ValueError('Select an existing short-exposure TIFF.')
            if options.calibration == 'spcc' and not all((options.solve_center, options.focal, options.pixel_size, options.sensor)):
                raise ValueError('Enter RA Dec, focal length, pixel size and OSC sensor on the SPCC tab.')
            if not options.siril:
                args.extend(['--siril', str(find_siril())])
        except (OSError, ValueError) as error:
            messagebox.showerror('Check Render Settings', str(error), parent=self.root)
            return
        self.running = True
        self.output = self.preview = None
        self.set_log('')
        self.redraw_preview()
        self.run_button.state(['disabled'])
        self.open_button.state(['disabled'])
        self.progress.start(14)
        self.status.set('Aligning exposures before opening the mask editor...' if options.paint_mask else 'Rendering...')
        launcher = Path(__file__).resolve().parents[1] / f'siril_render{Path(__file__).suffix}'
        threading.Thread(target=self.run_job, args=([sys.executable, str(launcher), *args], output), daemon=True).start()
        self.root.after(75, self.finish_render)

    def run_job(self, command, output):
        """Capture the CLI result in a worker thread; do not call Tk there."""
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.results.put((result.returncode, result.stdout, output))
        except OSError as error:
            self.results.put((1, str(error), output))

    def finish_render(self):
        """Load the latest preview and applied stretch, or display the failure log."""
        try:
            code, log, output = self.results.get_nowait()
        except queue.Empty:
            self.root.after(75, self.finish_render)
            return
        self.running = False
        self.progress.stop()
        self.run_button.state(['!disabled'])
        self.set_log(log)
        if output.is_dir():
            self.output = output
            self.open_button.state(['!disabled'])
        if code:
            self.status.set('Render failed. See Run Log.')
            self.viewer.select(1)
            return
        trial = output / 'essai_01'
        diagnostic = output / 'diagnostic.png'
        try:
            if diagnostic.is_file():
                status = 'Source preview only. Select its known state to render.'
                path = diagnostic
            else:
                audit = json.loads((trial / 'rendu.json').read_text(encoding='utf-8'))
                status = f'Exported {audit["output"]}. Applied stretch: {audit["stretch_applied"]:g}.'
                path = trial / 'apercu.png'
            with Image.open(path) as image:
                self.preview = image.copy(), not diagnostic.is_file()
        except (OSError, ValueError, KeyError) as error:
            self.set_log(f'{log}\n{error}')
            self.status.set('Could not load the preview. See Run Log.')
            self.viewer.select(1)
            return
        self.status.set(status)
        self.viewer.select(0)
        self.fit_preview()

    def fitted_preview_view(self):
        """Return the image origin and scale when the whole preview fits."""
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.preview is None or width < 3 or height < 35:
            return None
        source, _ = self.preview
        scale = min(1, width / source.width, (height - 28) / source.height)
        return (width - source.width * scale) / 2, (height - source.height * scale + 28) / 2, scale

    def fit_preview(self, _event=None):
        """Reset the zoom to fit the entire preview."""
        self.preview_view = None
        self.redraw_preview()

    def zoom_preview(self, event):
        """Keep the image point under the wheel at the same canvas position."""
        fitted = self.fitted_preview_view()
        if fitted is None:
            return
        left, top, scale = self.preview_view or fitted
        source, _ = self.preview
        x, y = event.x, event.y
        if not (left <= x < left + source.width * scale and max(28, top) <= y < top + source.height * scale):
            return
        if event.num == 4 or event.delta > 0:
            target = min(scale * 1.25, max(scale, fitted[2] * 8))
        elif event.num == 5 or event.delta < 0:
            target = scale / 1.25
        else:
            return
        if target <= fitted[2] * (1 + 1e-9):
            self.fit_preview()
        elif target != scale:
            ratio = target / scale
            self.preview_view = x + (left - x) * ratio, y + (top - y) * ratio, target
            self.redraw_preview()
        return 'break'

    def redraw_preview(self, _event=None):
        """Draw only the visible part of the preview with aligned captions."""
        self.canvas.delete('all')
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        fitted = self.fitted_preview_view()
        if fitted is None:
            self.photo = None
            self.canvas.create_text(width // 2, height // 2, text='No preview', fill='#b2bfc4')
            return
        source, paired = self.preview
        left, top, scale = self.preview_view or fitted
        right, bottom = left + source.width * scale, top + source.height * scale
        clip_left, clip_top = max(0, round(left)), max(28, round(top))
        clip_right, clip_bottom = min(width, round(right)), min(height, round(bottom))
        if clip_right > clip_left and clip_bottom > clip_top:
            box = (max(0, (clip_left - left) / scale), max(0, (clip_top - top) / scale),
                   min(source.width, (clip_right - left) / scale), min(source.height, (clip_bottom - top) / scale))
            image = source.resize((clip_right - clip_left, clip_bottom - clip_top), Image.Resampling.LANCZOS, box)
            self.photo = ImageTk.PhotoImage(image, master=self.root)
            self.canvas.create_image(clip_left, clip_top, image=self.photo, anchor='nw')
        middle = (left + right) / 2
        captions = (('Before', left, middle), ('After', middle, right)) if paired else (('Source', left, right),)
        for caption, start, end in captions:
            start, end = max(0, start), min(width, end)
            if end - start >= 45:
                self.canvas.create_text((start + end) / 2, max(14, top - 14), text=caption, fill='#e8eeee')

    def set_log(self, text):
        """Replace the read-only render transcript."""
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.insert('1.0', text)
        self.log.configure(state='disabled')

    def open_output(self):
        """Open the latest output folder in the system file browser."""
        if self.output is not None:
            try:
                if hasattr(os, 'startfile'):
                    os.startfile(self.output)
                else:
                    webbrowser.open(self.output.as_uri())
            except OSError as error:
                messagebox.showerror('Cannot Open Output', str(error), parent=self.root)

    def close(self):
        """Keep the window alive while the renderer is writing its output."""
        if self.running:
            self.status.set('Wait for the current render, or cancel in the HDR mask editor.')
        else:
            self.root.destroy()


def launch(siril=None):
    """Open the desktop interface with an optional preselected Siril executable."""
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise RuntimeError(str(error)) from error
    RendererWindow(root, siril)
    root.mainloop()