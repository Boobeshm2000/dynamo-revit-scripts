$ErrorActionPreference = 'Stop'
$drawingName = $env:CODEX_BEAM_DWG_NAME
$outputFile = $env:CODEX_BEAM_EXPORT_PATH
$application = $null
foreach ($version in @('AutoCAD.Application.24.2', 'AutoCAD.Application.24.3', 'AutoCAD.Application.25.0', 'AutoCAD.Application')) {
    try {
        $application = [Runtime.InteropServices.Marshal]::GetActiveObject($version)
        if ($application) { break }
    } catch { }
}
if (-not $application) { throw 'Open the source DWG in AutoCAD before running Dynamo.' }
$documents = if ($drawingName) {
    @($application.Documents | Where-Object { $_.Name -like "*$drawingName*" })
} else {
    @($application.ActiveDocument)
}
if ($documents.Count -ne 1) { throw "Expected one open AutoCAD drawing matching $drawingName. Found $($documents.Count)." }
[System.IO.File]::WriteAllText(($outputFile + '.selected'), $documents[0].Name)
$writer = [System.IO.StreamWriter]::new($outputFile, $false, [System.Text.Encoding]::UTF8)
try {
    foreach ($entity in $documents[0].ModelSpace) {
        try {
            $kind = $entity.ObjectName
            if ($kind -in @('AcDbText','AcDbMText')) {
                $position = $entity.InsertionPoint
                $value = $entity.TextString -replace '[\r\n|]', ' '
                $writer.WriteLine(('text|{0}|{1}|{2}|{3}|{4}|{5}' -f $entity.Layer,$entity.Handle,$position[0],$position[1],$entity.Rotation,$value))
            } elseif ($kind -eq 'AcDbPolyline') {
                $c = @($entity.Coordinates)
                $count = [int]($c.Count / 2)
                $segments = if ($entity.Closed) { $count } else { $count - 1 }
                for ($i = 0; $i -lt $segments; $i++) {
                    $j = ($i + 1) % $count
                    $writer.WriteLine(('line|{0}|{1}-{2}|{3}|{4}|{5}|{6}' -f $entity.Layer,$entity.Handle,$i,$c[2*$i],$c[2*$i+1],$c[2*$j],$c[2*$j+1]))
                }
            } elseif ($kind -eq 'AcDbLine') {
                $start = $entity.StartPoint
                $end = $entity.EndPoint
                $writer.WriteLine(('line|{0}|{1}|{2}|{3}|{4}|{5}' -f $entity.Layer,$entity.Handle,$start[0],$start[1],$end[0],$end[1]))
            }
        } catch { }
    }
} finally {
    $writer.Dispose()
}
