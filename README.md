# Standalone Siril Renderer

Render one stacked TIFF or combine two exposures of the same field. The
script calls Siril directly and does not require an MCP server or package.

**Demo:** [Watch Siril Renderer on YouTube](https://youtu.be/MUgBF5xi3pU).

**Support the project:** [Buy me a coffee on Ko-fi](https://ko-fi.com/vincentmidj).

## Portable Windows Download

Download [SirilRenderer-Windows-x64.zip](https://github.com/midj38/siril_renderer_script/releases/latest/download/SirilRenderer-Windows-x64.zip),
extract the **entire** ZIP, and double-click `SirilRenderer.exe`. Python,
Tkinter, and the Python dependencies are included. Keep `runtime` beside the
launcher. Install [Siril 1.4.5 or newer](https://siril.org/download/) separately;
if it is not detected, select `siril-cli.exe` in the **Input** tab.

The [latest GitHub release](https://github.com/midj38/siril_renderer_script/releases/latest)
also includes the matching source archives under **Assets**.

## Requirements for Running From Source

- **Python 3.10 or newer.** Install the packages in [requirements.txt](requirements.txt):
  NumPy, Pillow, Astropy, tifffile, imagecodecs (compressed TIFFs), and SciPy (HDR).
- **Siril CLI 1.4.5 or newer**, tested with 1.4.5. Install Siril separately;
  its executable and runtime files are not included in this folder. If it is
  not on `PATH` or in the default Windows installation folder, pass
  `--siril 'C:\path\to\siril\bin\siril-cli.exe'` or set `SIRIL_CLI`.
- **Tkinter** is needed for `--gui` and `--paint-mask`. It is available with the
  standard Windows Python installer if the Tcl/Tk component is enabled.
- **Siril access to Gaia** is needed for SPCC. For TLS trust errors, point
  `SSL_CERT_FILE` and `CURL_CA_BUNDLE` to a trusted CA bundle. Keep certificate
  validation enabled.

> **Note: Gaia, SPCC, and TLS**
>
> - **Gaia** is an ESA space mission. Its catalog provides precise star positions
>   and, for many stars, measurements of how their light varies with wavelength.
> - **SPCC** (*Spectrophotometric Color Calibration*) matches stars in a linear
>   RGB image to Gaia stars. Siril uses their spectra and the camera and filter
>   profiles to predict their red, green, and blue brightness ratios, then
>   adjusts the channel gains. By contrast, `--calibration sky` only neutralizes
>   the background.
> - **TLS** is the security layer used by HTTPS. Siril verifies the server's
>   certificate when downloading Gaia spectra. A certificate trust error can
>   stop SPCC even if plate solving succeeded. A trusted CA bundle can fix the
>   error without disabling certificate verification.

## Build the Portable Windows Package From Source

Use Windows 10 or 11 x64 with PowerShell, the .NET Framework 4.x compiler
included with Windows, and internet access for the Python dependencies.

1. Download the [WinPython x64 3.13 dot self-extractor](https://github.com/winpython/winpython/releases/download/2026-04/WinPython64-3.13.18.0dot.exe)
  from the [official WinPython releases](https://github.com/winpython/winpython/releases).
  The ZIP uses a portable runtime with `pip` and Tcl/Tk, not the standard
  CPython embeddable ZIP, which does not include them. Run the downloaded
  self-extractor and note the extracted `WPy64-313180\python` directory.
2. From the `script_siril` source folder, run the following in PowerShell.
  Replace the example WinPython path with the directory containing its
  `python.exe`. Choose a fresh output directory for each build.

  ```powershell
  $pythonHome = 'C:\Downloads\WPy64-313180\python'
  $output = Join-Path $PWD 'dist'
  .\portable\build.ps1 -PythonHome $pythonHome -OutputDirectory $output
  ```

3. The build creates `dist\SirilRenderer-Source.zip` with the renderer sources
  and build files, and `dist\SirilRenderer-Windows-x64.zip` with the launcher,
  compiled renderer bytecode, the portable runtime, and license notices.
  Extract the Windows ZIP to a different folder,
  preferably on a Windows machine with Siril but without Python installed.
  Double-click the launcher, open a linear TIFF, render with **Automatic**,
  change the stretch to **Manual**, and verify the exported image and preview.
  Publish both ZIPs together as GitHub Release assets so the matching GPL
  sources are available alongside the Windows build. Do not upload the EXE
  alone: it needs the other files in the Windows ZIP.

The launcher is built from [portable/Launcher.cs](portable/Launcher.cs). The
build copies WinPython and installs dependencies in the copy; it does not
change the downloaded runtime or the renderer sources.

## Quick Start on Windows From Source

Unzip the folder and run the following in PowerShell from the extracted
`script_siril` directory. Replace the TIFF paths with your own.

```powershell
python -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r requirements.txt
& $python .\siril_render.py --help
& $python .\siril_render.py --gui
& $python .\siril_render.py 'C:\images\long.tif' --state linear --stretch auto --denoise 0.25 --calibration sky --show --output single_trial
& $python .\siril_render.py 'C:\images\long.tif' --state linear --short 'C:\images\short.tif' --short-state linear --paint-mask --format jpg --output hdr_trial
```

In the desktop interface, select the TIFF and its state on **Input**, choose
your settings on **Rendering**, then click **Render**. The before/after preview
and the applied stretch appear in the window. Scroll over the preview to zoom
in or out around the pointer, and double-click to fit the whole image again.
Use **HDR Mask** for a second
exposure, **SPCC** to enter calibration profiles, and **Run Log** to diagnose a
failed render. Each click creates a separate output folder under **Output parent**
or beside the primary TIFF if that field is blank. Hover over a tab or field
label for a short explanation.

The **SPCC** tab is prefilled for a stock Canon EOS R50 and RF-S 18-150 mm
lens at **150 mm** actual focal length. The native pixel pitch is about
**3.72 um** (22.3 mm sensor width over 6000 pixels). Enter the field's RA and
Dec yourself, and adjust the focal length or pixel size for other acquisitions
or resampled stacks. Siril 1.4.5's verified profile list has no exact R50 curve;
**Canon EOS 600D** is a tested approximation. The defaults assume no external
filter, use **Full spectrum (no filter)** to avoid applying the stock filter
twice, and use **Star, type G2(v)** as the white reference. See the
[Siril SPCC documentation](https://siril.readthedocs.io/en/stable/processing/color-calibration/spcc.html).
SPCC stays off until selected on **Rendering**, and requires linear RGB.

### Iris Example From the Repository

From the repository root, these commands use the existing Python environment
and Siril executable, without starting the MCP server:

```powershell
& .\cyril_mcp\.venv\Scripts\python.exe .\script_siril\siril_render.py '.\NGC7023 Iris 200mm.tif' --state linear --crop 1800 1050 1800 1400 --stretch auto --denoise 0.25 --calibration sky --show --siril '.\cyril_mcp\.tools\siril-1.4.5\siril\bin\siril-cli.exe' --output ".\essai_iris_$(Get-Date -Format yyyyMMdd_HHmmss)"
& .\cyril_mcp\.venv\Scripts\python.exe .\script_siril\siril_render.py --gui --siril '.\cyril_mcp\.tools\siril-1.4.5\siril\bin\siril-cli.exe'
```

## Rendering Options

- Declare `linear`, `stretched`, or `unknown`. The last produces only a
  diagnostic preview. Accepted inputs are mono or RGB TIFFs with `uint16`,
  `uint32`, or `float32` samples. Single-stack TIFF exports retain the input
  sample type; HDR TIFFs use float32. JPEG exports are 8-bit. Select `fits` in
  **Export format** or pass `--format fits` to save the final render in
  32-bit floating-point FITS. This is separate from the linear HDR master.
- For linear inputs, **Default** uses an asinh strength of `10`, **Automatic**
  (`--stretch auto`) estimates a strength from luminance percentiles, **Manual**
  (`--stretch NUMBER`) uses the supplied value, and **Off** (`--stretch 0`)
  disables stretching. Already stretched inputs are not stretched again.
  The render report records the applied strength.
- `--denoise 0` skips filtering. Values up to `1` blend in the result of
  Siril's NL-Bayes filter. **Background removal (degree)** controls Siril
  `subsky`: `0` is off (default), `1` subtracts a planar gradient, and `2`
  subtracts a curved quadratic model. Start with `1` for a simple brightness
  slope; try `2` only if a curved gradient remains. Inspect faint nebulosity
  for lost structure, and leave correction off when the object fills the field.
- `--loop` prompts for `<denoise> <stretch> <none|sky|spcc>` and recalculates
  each trial from the same base. `sky` is additive sky neutralization, not
  SPCC. SPCC requires linear RGB, the exact Siril sensor profile name, field
  center (`--solve-center` in degrees), focal length, and pixel size.
- The automatic HDR mask selects highlights and, for linear inputs, deficits
  relative to the normalized short exposure. `--paint-mask` edits that mask;
  add `--no-auto-mask` to start blank, or use `--mask` to import a grayscale
  image at the dimensions of the cropped long exposure. White favors the
  short exposure. The script rejects unreliable registration. A small
  residual distortion may be corrected with a second interpolation of the
  short exposure. Two stretched inputs produce a visual blend, not a linear master.

Each run needs a new output directory. It contains a before/after preview,
trial settings, source hashes, the detected Siril version, and scripts and
logs for native operations. HDR also saves the mask and the FITS master.
The input files are never overwritten.