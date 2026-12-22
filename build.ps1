param([switch]$Release)
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
if (-not $Release) {
    foreach ($file in @('.venv\Scripts\pythonw.exe', 'studio.py', 'dev_launcher.cs', 'libriichi.pyd', 'libriichi3p.pyd', 'assets\Mortal-3p\model.onnx', 'assets\Mortal-S42-onnx\model.onnx', 'assets\mahjong_soul_vision-onnx\model.onnx')) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing: $file" }
    }
    $launcher = Join-Path $PSScriptRoot 'RiichiStudio.exe'
    if (!(Test-Path -LiteralPath $launcher) -or (Get-Item -LiteralPath 'dev_launcher.cs').LastWriteTimeUtc -gt (Get-Item -LiteralPath $launcher).LastWriteTimeUtc) {
        $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
        & $compiler /nologo /target:winexe /codepage:65001 /optimize+ /r:System.Windows.Forms.dll "/out:$launcher" dev_launcher.cs
        if ($LASTEXITCODE -ne 0) { throw "Launcher build failed" }
    }
    Write-Output $launcher
    return
}
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path libriichi.pyd)) { throw "请先按 README 编译 libriichi.pyd" }
if (!(Test-Path libriichi3p.pyd) -or !(Test-Path assets/Mortal-3p/model.onnx)) { throw "请先按 README 准备三麻编码器和权重" }
& $python fetch_models.py
if ($LASTEXITCODE -ne 0) {throw "模型校验失败"}
& $python -c "from sanma_model import weights; assert weights() is not None"
if ($LASTEXITCODE -ne 0) {throw "三麻模型校验失败"}
& $python -m PyInstaller --noconfirm --windowed --onedir --name RiichiStudio --add-data 'assets;assets' --add-data 'konten_*.json;.' --add-data 'four_risk_fit.json;.' --add-data 'dev/konten-*.html;dev' --add-data 'dev/konten-home.json;dev' --add-data 'dev/konten-games.csv;dev' --add-data 'third_party/vision;third_party/vision' --add-data 'LICENSE;.' --hidden-import libriichi3p --hidden-import cv2 --hidden-import PIL.ImageQt --collect-binaries onnxruntime --exclude-module IPython --exclude-module matplotlib --exclude-module pytest --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtQml studio.py
if ($LASTEXITCODE -ne 0) {throw "打包失败"}
Copy-Item README.md,LICENSE -Destination dist/RiichiStudio
Copy-Item -LiteralPath table_extension -Destination dist/RiichiStudio -Recurse -Force

$licenseRoot='dist/RiichiStudio/notices'
New-Item -ItemType Directory -Force $licenseRoot | Out-Null
Get-ChildItem .venv/Lib/site-packages/*dist-info -Directory | Where-Object Name -Match '^(PySide|shiboken|numpy|pillow|mahjong|opencv|riichienv|flatbuffers|packaging|protobuf|windows_capture)' | ForEach-Object {
    $folder=Join-Path $licenseRoot $_.Name
    New-Item -ItemType Directory -Force $folder | Out-Null
    Get-ChildItem -LiteralPath $_.FullName | Where-Object Name -Match 'license|copying|notice' | Copy-Item -Destination $folder -Recurse -Force
}
Copy-Item .venv/Lib/site-packages/onnxruntime/LICENSE -Destination "$licenseRoot/onnxruntime.txt"
Copy-Item .venv/Lib/site-packages/onnxruntime/ThirdPartyNotices.txt -Destination "$licenseRoot/onnxruntime-notices.txt"
Copy-Item "$(& $python -c 'import sys;print(sys.base_prefix)')\LICENSE.txt" -Destination "$licenseRoot/python.txt"
