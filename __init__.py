$inits = @(
    "backend\app\__init__.py",
    "backend\app\db\__init__.py",
    "backend\app\security\__init__.py",
    "backend\app\agent\__init__.py",
    "backend\app\telemetry\__init__.py"
)
foreach ($f in $inits) { New-Item -ItemType File -Force -Path $f | Out-Null }