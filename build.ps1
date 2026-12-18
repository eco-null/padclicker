# Builds dist\padclicker.exe.
# Usage: .\build.ps1   (needs Python 3.10+; set the PYTHON environment variable to pick an interpreter)
#
# On first run it downloads the signed ViGEmBus and HidHide installers from Nefarius' GitHub releases
# into vendor\drivers and copies SDL2.dll into vendor\sdl. Every file is checked against a pinned
# SHA-256, and the installers must carry a valid Authenticode signature.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$py = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$venv = Join-Path $env:TEMP 'padclicker-build-venv'
$work = Join-Path $env:TEMP 'padclicker-build'

$vendor = @(
    @{ Path = 'vendor\drivers\ViGEmBus_1.22.0_x64_x86_arm64.exe'
       Url  = 'https://github.com/nefarius/ViGEmBus/releases/download/v1.22.0/ViGEmBus_1.22.0_x64_x86_arm64.exe'
       Sha  = '89220A7865076B342892F98865F3499FB7C4CFD673159E89D352C360FD014C6A'; Signed = $true },
    @{ Path = 'vendor\drivers\HidHide_1.5.230_x64.exe'
       Url  = 'https://github.com/nefarius/HidHide/releases/download/v1.5.230.0/HidHide_1.5.230_x64.exe'
       Sha  = 'F4BBBCB82E6258641B887C74BC81C4C5F66E4AA811808DFC304347687B7605F6'; Signed = $true },
    @{ Path = 'vendor\sdl\SDL2.dll'; Url = $null
       Sha  = 'B37740A72A7A9706216DF9F0134894BB7A850B356FD149398C67D874CBCFACB4'; Signed = $false }
)

if (-not (Test-Path "$venv\Scripts\python.exe")) { & $py -m venv $venv }
& "$venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check `
    pyinstaller==6.22.3 pillow==13.0.0 vgamepad==0.2.0 pystray==0.19.5 pysdl2-dll==2.32.10

foreach ($v in $vendor) {
    $dest = Join-Path $here $v.Path
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    if (-not (Test-Path $dest)) {
        if ($v.Url) {
            Write-Host "Downloading $($v.Url)"
            Invoke-WebRequest -Uri $v.Url -OutFile $dest -UseBasicParsing
        } else {
            $dll = & "$venv\Scripts\python.exe" -c "import sdl2dll; print(sdl2dll.get_dllpath())"
            Copy-Item (Join-Path $dll 'SDL2.dll') $dest
        }
    }
    if ((Get-FileHash $dest -Algorithm SHA256).Hash -ne $v.Sha) { throw "SHA-256 mismatch: $($v.Path)" }
    if ($v.Signed -and (Get-AuthenticodeSignature $dest).Status -ne 'Valid') { throw "Invalid signature: $($v.Path)" }
}

& "$venv\Scripts\python.exe" "$here\make_icon.py"
& "$venv\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed --name padclicker `
    --icon "$here\padclicker.ico" `
    --add-data "$here\padclicker.ico;." --add-data "$here\padclicker.png;." `
    --add-data "$here\vendor\drivers;vendor\drivers" --add-data "$here\vendor\sdl\SDL2.dll;vendor\sdl" `
    --collect-all vgamepad --hidden-import pystray._win32 `
    --distpath "$here\dist" --workpath $work --specpath $work "$here\padclicker.py"
Write-Host "Done: $here\dist\padclicker.exe"
