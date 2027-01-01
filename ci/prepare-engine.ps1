$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$repo = $PWD.Path
$src = Join-Path $env:RUNNER_TEMP 'locked-ops'
$source = Join-Path $env:RUNNER_TEMP 'ops.zip'
$sha='831bd4bd13b7dcdebdd3558205994a89102456894337643961cd1888caec5091'
curl.exe -fL --retry 3 -o $source 'https://github.com/Hector-xue/IvyeaOps/releases/download/v1.14.8/IvyeaOps-v1.14.8.zip'
if ((Get-FileHash $source -Algorithm SHA256).Hash -ne $sha) { throw 'Wrong upstream source digest' }
Expand-Archive -LiteralPath $source -DestinationPath $src
Set-Location "$src/IvyeaOps"
$agent='c426d9b0f0006fc04b2313e86b99dde43c7bcfb5'
$manifest=Get-Content "$repo/ci/versions.json" | ConvertFrom-Json
if($manifest.agent -ne $agent -or $manifest.ops -ne '37f7da800d39c39bb9accb362e9996e1ac60d1eb'){throw 'Wrong release'}
python -m pip install --only-binary=:all: --require-hashes -r server/locks/windows-312.txt
python -m pip install --no-index -r server/requirements.txt
python -m pip install pyinstaller pywin32 ./agent
python -m pip check
python -c "import ivyea_agent; assert ivyea_agent.__version__=='1.17.2'"
$argsList=@('--noconfirm','--clean','--onedir','--console','--hidden-import','win32job',
  '--hidden-import','win32api','--collect-all','winpty','--collect-all','playwright',
  '--collect-all','ivyea_agent','--collect-submodules','ivyea_agent',
  '--collect-submodules','app.services.selection','--hidden-import','app.services.selection.source_warehouse',
  '--hidden-import','app.services.selection.source_helium10','--hidden-import','app.services.selection.source_sorftime',
  '--hidden-import','app.services.selection.source_xiyou','--name','IvyBetaEngine',
  '--icon',"$repo/desktop/ivy.ico",'--paths','server',"$repo/runtime/engine.py")
python -m PyInstaller @argsList
$dest = Join-Path $repo 'workbench'
Move-Item -LiteralPath 'dist/IvyBetaEngine' -Destination $dest
# A second name for the same onedir entry lets Ops call its native driver
# directly. No cmd.exe wrapper, user PATH edits, or global launcher.
Copy-Item -LiteralPath "$dest/IvyBetaEngine.exe" -Destination "$dest/ivyea.exe"
New-Item -ItemType Directory -Path "$dest/docs" | Out-Null
foreach ($guide in @('USAGE.md','CONFIG.md','INTEGRATIONS.md','lingxing-erp-guide.md')) {
  Copy-Item -LiteralPath "docs/$guide" -Destination "$dest/docs/$guide"
}
New-Item -ItemType Directory -Path "$dest/client" | Out-Null
Copy-Item -LiteralPath 'client/dist' -Destination "$dest/client/dist" -Recurse
Copy-Item -LiteralPath 'client/public' -Destination "$dest/client/public" -Recurse
Copy-Item -LiteralPath 'skills' -Destination "$dest/skills" -Recurse
Copy-Item -LiteralPath 'LICENSE' -Destination "$dest/LICENSE-Ops"
Set-Content "$dest/VERSION" -value 'v1.14.8' -Encoding ascii
if(!(Test-Path "$dest/client/dist/index.html")){ throw "No operations workspace" }
Set-Location $repo
