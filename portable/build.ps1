param(
    [Parameter(Mandatory = $true)][string]$PythonHome,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$source = Split-Path -Parent $PSScriptRoot
$pythonHome = (Resolve-Path -LiteralPath $PythonHome).Path
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$bundle = Join-Path $OutputDirectory 'SirilRenderer'
$archive = Join-Path $OutputDirectory 'SirilRenderer-Windows-x64.zip'
$sourceBundle = Join-Path $OutputDirectory 'SirilRenderer-Source'
$sourceArchive = Join-Path $OutputDirectory 'SirilRenderer-Source.zip'

if (!(Test-Path -LiteralPath (Join-Path $pythonHome 'python.exe') -PathType Leaf)) {
    throw 'PythonHome must be the extracted WinPython directory containing python.exe.'
}
foreach ($path in $bundle, $archive, $sourceBundle, $sourceArchive) {
    if (Test-Path -LiteralPath $path) {
        throw 'Choose a new output directory to avoid overwriting an existing bundle.'
    }
}

New-Item -ItemType Directory -Path $bundle -Force | Out-Null
$runtime = Join-Path $bundle 'runtime'
Copy-Item -LiteralPath $pythonHome -Destination $runtime -Recurse
$python = Join-Path $runtime 'python.exe'
& $python -I -B -c "import pip, sys, sysconfig, tkinter; assert sys.version_info >= (3, 10); assert sysconfig.get_platform() == 'win-amd64'; root = tkinter.Tk(); root.destroy()"
if ($LASTEXITCODE -ne 0) { throw 'The portable runtime must include x64 Python, pip, and working Tkinter.' }

$requirements = Join-Path $source 'requirements.txt'
& $python -I -B -m pip --isolated install --disable-pip-version-check --no-cache-dir --no-compile --only-binary=:all: -r $requirements
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

Get-ChildItem -LiteralPath $runtime -Recurse -Force -File -Filter '*.pyc' | Remove-Item -Force

New-Item -ItemType Directory -Path $sourceBundle | Out-Null
foreach ($name in 'siril_render.py', 'test_siril_render.py', 'siril_workflow', 'README.md', 'LICENSE', 'requirements.txt', 'portable', '.github') {
    Copy-Item -LiteralPath (Join-Path $source $name) -Destination $sourceBundle -Recurse -Exclude '__pycache__', '*.pyc'
}
Get-ChildItem -LiteralPath $sourceBundle -Recurse -Force -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force

foreach ($name in 'siril_render.py', 'siril_workflow', 'LICENSE') {
    Copy-Item -LiteralPath (Join-Path $sourceBundle $name) -Destination $bundle -Recurse
}
& $python -I -B -m compileall -q -b -f -s $bundle (Join-Path $bundle 'siril_render.py') (Join-Path $bundle 'siril_workflow')
if ($LASTEXITCODE -ne 0) { throw 'Application bytecode compilation failed.' }
Remove-Item -LiteralPath (Join-Path $bundle 'siril_render.py')
Get-ChildItem -LiteralPath (Join-Path $bundle 'siril_workflow') -Recurse -File -Filter '*.py' | Remove-Item

$launcher = Join-Path $bundle 'SirilRenderer.exe'
& $compiler /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll "/out:$launcher" (Join-Path $PSScriptRoot 'Launcher.cs')
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed.' }

& $python -E -s -B (Join-Path $bundle 'siril_render.pyc') --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Packaged renderer smoke test failed.' }

Compress-Archive -LiteralPath $bundle -DestinationPath $archive
Compress-Archive -LiteralPath $sourceBundle -DestinationPath $sourceArchive
Write-Output (Resolve-Path -LiteralPath $archive).Path
Write-Output (Resolve-Path -LiteralPath $sourceArchive).Path