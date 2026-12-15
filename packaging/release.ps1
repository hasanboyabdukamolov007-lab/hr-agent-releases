# HR-Agent relizi: o'rnatuvchini yig'adi, sha256 yozadi va GitHub Releases'ga yuklaydi.
# Ilovalar shu relizni avtomatik topib o'rnatadi (recruiter/updater.py).
#
#   powershell -ExecutionPolicy Bypass -File packaging\release.ps1 [-Version 2.1.1] [-Notes "..."]
#
# -Version berilsa recruiter\__init__.py dagi __version__ yangilanadi (yagona manba).
# Talab: gh CLI o'rnatilgan va `gh auth login` qilingan.
param(
    [string]$Version = "",
    [string]$Notes = "",
    [string]$Repo = "hasanboyabdukamolov007-lab/hr-agent-releases"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$init = Join-Path $root "recruiter\__init__.py"
$utf8 = New-Object System.Text.UTF8Encoding($false)

$text = [System.IO.File]::ReadAllText($init, $utf8)
if ($Version) {
    if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Versiya X.Y.Z ko'rinishida bo'lsin: $Version" }
    $text = [regex]::Replace($text, '__version__\s*=\s*"[^"]*"', "__version__ = `"$Version`"")
    [System.IO.File]::WriteAllText($init, $text, $utf8)
}
$m = [regex]::Match($text, '__version__\s*=\s*"(\d+\.\d+\.\d+)"')
if (-not $m.Success) { throw "recruiter\__init__.py dan versiya o'qilmadi" }
$ver = $m.Groups[1].Value
Write-Host "HR-Agent $ver relizi yig'ilmoqda..."

# build_windows.bat oxirida `pause` bor - stdin nul bo'lgani uchun kutmaydi.
# Nisbiy yo'l: loyiha papkasida bo'sh joy bor (My Drive), cmd qo'shtirnoqlari bilan muammo bo'lmasin.
Push-Location $root
try { cmd /c "packaging\build_windows.bat < nul" } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw "build_windows.bat xato bilan tugadi ($LASTEXITCODE)" }

$exe = Join-Path $env:LOCALAPPDATA "HR-Agent-build\src\dist\HR-Agent-Setup-$ver.exe"
if (-not (Test-Path $exe)) { throw "O'rnatuvchi topilmadi: $exe" }
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLowerInvariant()
$sha = "$exe.sha256"
[System.IO.File]::WriteAllText($sha, "$hash  HR-Agent-Setup-$ver.exe`n", (New-Object System.Text.UTF8Encoding($false)))
Write-Host "SHA256: $hash"

if (-not $Notes) { $Notes = "HR-Agent $ver. Ilova yangilanishni avtomatik o'rnatadi (Sozlamalar - Hisobim)." }
gh release create "v$ver" "$exe" "$sha" --repo $Repo --title "HR-Agent $ver" --notes $Notes
if ($LASTEXITCODE -ne 0) { throw "gh release create xato bilan tugadi ($LASTEXITCODE)" }
Write-Host "Tayyor: https://github.com/$Repo/releases/tag/v$ver"
