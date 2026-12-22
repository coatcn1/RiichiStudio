param([string]$Compiler='makensis.exe')
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$root=(Resolve-Path dist/RiichiStudio).Path
foreach ($file in 'RiichiStudio.exe','_internal/four_risk_fit.json','_internal/konten_fit.json','table_extension/manifest.json','notices/python.txt') {
    if (!(Test-Path (Join-Path $root $file))) { throw "Missing $file" }
}
& .\.venv\Scripts\python.exe -c 'from bundle import sources; sources()'
if ($LASTEXITCODE) { throw 'Source bundle failed' }
@"
雀研室 1.0.0 已安装。双击桌面「雀研室」即可启动，离线练习无需插件。

浏览器插件 0.3.3
1. 在 Chrome 打开 chrome://extensions 或在 Edge 打开 edge://extensions
2. 开启开发者模式，选择「加载已解压的扩展程序」。
3. 选择 %LOCALAPPDATA%\Programs\RiichiStudio\table_extension 文件夹。
   开始菜单「雀研室 → 浏览器插件目录」也能打开它，复制地址栏路径即可。
4. 刷新游戏页面。若已装旧版，请避免同时启用两份。

卸载请使用 Windows 已安装的应用。个人设置、牌风和日志会保留。浏览器中的插件可在扩展页移除。
"@ | Set-Content "$root\安装说明.txt" -Encoding utf8BOM
Compress-Archive "$root\table_extension\*" dist/RiichiStudio-Extension-0.3.3.zip -Force
$items=Get-ChildItem $root -Recurse | Where-Object FullName -NotMatch '__pycache__'
$items | Sort-Object FullName -Descending | ForEach-Object {
    $cmd=if ($_.PSIsContainer) {'RMDir'} else {'Delete'}
    $cmd+' "$INSTDIR'+$_.FullName.Substring($root.Length)+'"'
} | Set-Content dist/uninstall-files.nsh -Encoding utf8BOM
& $Compiler /V2 installer.nsi
if ($LASTEXITCODE) { throw 'Installer failed' }
