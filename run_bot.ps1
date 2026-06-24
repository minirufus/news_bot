Write-Host "=== Запуск MAX News Bot ===" -ForegroundColor Cyan

# Start SSH tunnel
Write-Host "Запуск SSH туннеля serveo.net..." -ForegroundColor Yellow
$job = Start-Job -ScriptBlock {
    ssh -o StrictHostKeyChecking=no -R 80:localhost:8080 serveo.net 2>&1
}
Start-Sleep -Seconds 5

# Read URL from job output
$output = Receive-Job -Job $job
Write-Host "Output: $output" -ForegroundColor Gray

$url = ""
foreach ($line in $output) {
    if ($line -match "Forwarding HTTP traffic from (.+)") {
        $url = $matches[1]
        break
    }
}

if (-not $url) {
    Write-Host "Не удалось получить URL туннеля. Вывод:" -ForegroundColor Red
    $output | ForEach-Object { Write-Host $_ }
    Read-Host "Нажми Enter для выхода"
    exit 1
}

Write-Host "Туннель: $url" -ForegroundColor Green

# Start bot
Write-Host "Запуск бота..." -ForegroundColor Yellow
$botJob = Start-Job -ScriptBlock {
    param($u)
    Set-Location "C:\Users\Nevsky\Desktop\news_botmizo"
    python bot_max.py $u 2>&1
} -ArgumentList $url

Start-Sleep -Seconds 3
$botOutput = Receive-Job -Job $botJob
Write-Host $botOutput

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Бот запущен! Пиши /старт или /новости в чат" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Для остановки нажми Ctrl+C" -ForegroundColor Yellow
Write-Host ""

# Keep showing logs
while ($true) {
    Start-Sleep -Seconds 5
    $newOut = Receive-Job -Job $botJob
    if ($newOut) { Write-Host $newOut }
    $tunnelOut = Receive-Job -Job $job
    if ($tunnelOut) { Write-Host "(tunnel) $tunnelOut" }
    
    $botState = $botJob.State
    $tunnelState = $job.State
    if ($botState -eq "Failed" -or $tunnelState -eq "Failed") {
        Write-Host "Процесс остановился! Bot: $botState, Tunnel: $tunnelState" -ForegroundColor Red
        break
    }
}
