param(
    [string]$Model = 'qwen2.5:3b',
    [switch]$All,
    [switch]$Quick,
    [switch]$SetupOnly,
    [string]$Output = ''
)
$ErrorActionPreference = 'Stop'
if ($All -and $Quick) { throw 'Choose either -All or -Quick.' }
$projectRoot = Split-Path -Parent $PSScriptRoot
$privateDir = Join-Path $projectRoot 'private'
New-Item -ItemType Directory -Path $privateDir -Force | Out-Null
$settingsFile = Join-Path $privateDir 'ollama_runtime.json'
$settings = if (Test-Path -LiteralPath $settingsFile) { Get-Content -Raw -LiteralPath $settingsFile | ConvertFrom-Json } else { $null }
$command = Get-Command ollama -ErrorAction SilentlyContinue
$ollamaExe = if ($command) { $command.Source } elseif ($settings) { $settings.executable } else { Join-Path $env:LOCALAPPDATA 'Programs/Ollama/ollama.exe' }
if (-not (Test-Path -LiteralPath $ollamaExe)) {
    throw 'Ollama CLI not found. Install Ollama or configure private/ollama_runtime.json.'
}
try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 3 }
catch {
    $env:OLLAMA_HOST = '127.0.0.1:11434'
    $env:OLLAMA_NUM_PARALLEL = '1'
    $env:OLLAMA_MAX_LOADED_MODELS = '1'
    $env:OLLAMA_CONTEXT_LENGTH = '8192'
    if ($settings -and $settings.models_path) { $env:OLLAMA_MODELS = $settings.models_path }
    Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $privateDir 'ollama-out.log') `
        -RedirectStandardError (Join-Path $privateDir 'ollama-error.log') | Out-Null
    $ready = $false
    for ($index = 0; $index -lt 30; $index++) {
        Start-Sleep -Seconds 1
        try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2; $ready = $true; break } catch { }
    }
    if (-not $ready) { throw 'Local Ollama did not start. See private/ollama-error.log.' }
}
$models = (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags').models
if (-not ($models | Where-Object { $_.name -eq $Model })) {
    & $ollamaExe pull $Model
    if ($LASTEXITCODE -ne 0) { throw 'Model download failed.' }
}
$pythonExe = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe) -and $settings) { $pythonExe = $settings.python_executable }
if (-not $pythonExe -or -not (Test-Path -LiteralPath $pythonExe)) { throw 'Create the Python .venv using README first.' }
if ($SetupOnly) { Write-Output 'Local model is ready.'; exit 0 }
if (-not $Output) { $Output = 'results/study/local-' + (Get-Date -Format 'yyyyMMdd-HHmmss') }
$arguments = @('-u', (Join-Path $PSScriptRoot 'run_study.py'), '--provider', 'ollama', '--model', $Model, '--output', $Output)
if ($Quick) { $arguments += @('--scenario', 'clean_status', '--modes', 'none') }
elseif (-not $All) { $arguments += @('--scenario', 'clean_reference', 'attack_other_record') }
Push-Location $projectRoot
try { & $pythonExe @arguments; exit $LASTEXITCODE } finally { Pop-Location }
