# CyberRisk AI - stop the backend, the interface and n8n started by start_windows.ps1
foreach ($port in 8000, 8501, 5678) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
        if ($p) {
            Write-Host "Stopping $($p.ProcessName) on port $port (PID $($p.Id))"
            Stop-Process -Id $p.Id -Force
        }
    }
}
Write-Host "CyberRisk AI stopped. Ollama keeps running (it is a separate application)."
