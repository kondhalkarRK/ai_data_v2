$ErrorActionPreference = 'Stop'
$wordDocApp = New-Object -ComObject Word.Application
$wordDocApp.Visible = $false
$wordDocApp.DisplayAlerts = 0
try {
    $vmGuideDoc = $wordDocApp.Documents.Open('E:\ai_data_rag\ai_data_v2\askdb\docs\Scio_Azure_VM_Setup_Guide.docx', $false, $true)
    try {
        $vmGuideDoc.ExportAsFixedFormat('E:\ai_data_rag\ai_data_v2\askdb\tmp\vm-guide-render\guide.pdf', 17)
    } finally { $vmGuideDoc.Close(0) }
} finally { $wordDocApp.Quit() }
Write-Output 'Word PDF export completed.'
