# Сборка Docker-образов всех сервисов (Windows PowerShell). Запуск из любой папки:
#   powershell -ExecutionPolicy Bypass -File lab3\docker\build-images.ps1
# В Minikube образы затем загружаются командой minikube image load (это делает scripts\deploy.ps1).
$ErrorActionPreference = "Continue"     # результат docker build проверяем по $LASTEXITCODE
$lab2 = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) "lab2"
if (-not (Test-Path "$lab2\docker-compose.yml")) { throw "Не найдена папка lab2 рядом с lab3: $lab2" }
$images = [ordered]@{
    "auth-service" = "services/auth-service/Dockerfile"; "user-service" = "services/user-service/Dockerfile"
    "product-service" = "services/product-service/Dockerfile"; "order-service" = "services/order-service/Dockerfile"
    "payment-service" = "services/payment-service/Dockerfile"; "notification-service" = "services/notification-service/Dockerfile"
    "gateway" = "gateway/Dockerfile"; "frontend" = "frontend/Dockerfile"
}
Push-Location $lab2
try {
    foreach ($name in $images.Keys) {
        Write-Host "`n=== shop/${name}:1.0 ===" -ForegroundColor Cyan
        docker build -f $images[$name] -t "shop/${name}:1.0" .
        if ($LASTEXITCODE -ne 0) { throw "Сборка $name не удалась" }
    }
} finally { Pop-Location }
docker images "shop/*"
