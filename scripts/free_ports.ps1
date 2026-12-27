<# Stops Cove processes started from this folder that still hold the given ports. Any other program is left alone and
   reported; the exit code is then 1. Usage: free_ports.ps1 -Ports "8000,8001,8080" #>
param([Parameter(Mandatory)][string]$Ports)
$root = Split-Path $PSScriptRoot -Parent
$blocked = $false
foreach ($port in $Ports -split '[, ]+') {
    $owners = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($id in $owners) {
        # the listener can be a child of the process that was started from this folder
        $cove = $false; $current = $id
        for ($i = 0; $i -lt 3 -and $current; $i++) {
            $process = Get-CimInstance Win32_Process -Filter "ProcessId=$current"
            if (-not $process) { break }
            $line = [string]$process.CommandLine
            if ($line.IndexOf("$root\", [StringComparison]::OrdinalIgnoreCase) -ge 0 -and $line -match 'uvicorn|vite') { $cove = $true; break }
            $current = $process.ParentProcessId
        }
        $name = (Get-Process -Id $id -ErrorAction SilentlyContinue).ProcessName
        if ($cove) {
            Write-Host "[Cove] Stopping an earlier Cove service on port $port (PID $id)"
            Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        } else {
            Write-Host "[ERROR] Port $port is used by another program: $name (PID $id). Close it and start Cove again."
            $blocked = $true
        }
    }
}
if ($blocked) { exit 1 }
