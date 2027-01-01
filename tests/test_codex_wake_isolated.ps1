# Isolated Windows PowerShell regression checks. No live GitHub, Codex or customer operations.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot '..\ops\scripts\Invoke-CodexWake.ps1'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($source, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
foreach ($name in @('Get-IssueUpdateKey','Get-IssueRevision','Get-PushedDispatchReceipt','Read-State','Write-Heartbeat')) {
    $node = $ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name}, $true)
    if (-not $node) { throw "Missing function $name" }
    . ([scriptblock]::Create($node.Extent.Text))
}
function Assert-True($value, [string]$label) {
    if (-not $value) { throw "FAIL: $label" }
    Write-Host "PASS: $label"
}
function Assert-Throws([scriptblock]$action, [string]$label) {
    $threw = $false
    try { & $action | Out-Null } catch { $threw = $true }
    Assert-True $threw $label
}
$queueRepository = 'example/isolated-fixture'
$script:revisionMode = 'valid'
$script:metaCalls = 0
function gh {
    $global:LASTEXITCODE = 0
    if ($args -contains '--paginate') {
        if ($script:revisionMode -eq 'error') { $global:LASTEXITCODE = 1; return 'fixture error' }
        if ($script:revisionMode -eq 'empty') { return }
        if ($script:revisionMode -eq 'duplicate') { return @(1..100) + @(100) }
        if ($script:revisionMode -eq 'partial') { return @(1..100) }
        return @(1..101)
    }
    $script:metaCalls++
    $count = if ($script:revisionMode -eq 'empty') { 0 } else { 101 }
    $stamp = if ($script:revisionMode -eq 'changed' -and ($script:metaCalls % 2 -eq 0)) { '2026-01-01T00:00:01Z' } else { '2026-01-01T00:00:00Z' }
    @{updated_at=$stamp;comments=$count;state='open'} | ConvertTo-Json -Compress
}
$revision = Get-IssueRevision 1
Assert-True ($revision.CommentCount -eq 101 -and $revision.HighestCommentId -eq 101) '101-comment snapshot'
$script:revisionMode = 'empty'
$empty = Get-IssueRevision 1
Assert-True ($empty.CommentCount -eq 0 -and $empty.HighestCommentId -eq 0) 'empty snapshot'
foreach ($mode in @('duplicate','partial','changed','error')) {
    $script:revisionMode = $mode
    $script:metaCalls = 0
    Assert-Throws { Get-IssueRevision 1 } "reject $mode snapshot"
}
$root = Join-Path ([System.IO.Path]::GetTempPath()) ('dispatcher-fixture-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root | Out-Null
try {
    $RepoPath = Join-Path $root 'work'
    $remote = Join-Path $root 'remote.git'
    function Run-Git {
        & git @args | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'fixture git command failed' }
    }
    Run-Git init --bare $remote
    Run-Git init $RepoPath
    Run-Git -C $RepoPath config user.name 'Fixture'
    Run-Git -C $RepoPath config user.email 'fixture@example.invalid'
    Run-Git -C $RepoPath remote add origin $remote
    $receiptName = 'Codex_Reply_Dispatch_1_fixture.md'
    $ackName = 'Codex_Read_Dispatch_1_fixture.md'
    $receiptPath = Join-Path $RepoPath $receiptName
    $ackPath = Join-Path $RepoPath $ackName
    $dispatch = 'fixture'
    $key = 'example/isolated-fixture#1'
    $lines = @("Dispatch-ID: $dispatch","Assignment: $key","Inspected-Issue-Updated-At: $($revision.UpdatedAt)","Inspected-Through-Comment-ID: 101","Inspected-Comment-Count: 101","Work-item state: PR_OPEN")
    function Publish-Receipt([string[]]$content) {
        $content | Set-Content -LiteralPath $receiptPath -Encoding ascii
        Run-Git -C $RepoPath add -- $receiptName
        Run-Git -C $RepoPath commit -m 'fixture receipt'
        Run-Git -C $RepoPath push origin HEAD:refs/heads/fixture
    }
    Publish-Receipt ($lines -replace 'Through-Comment-ID: 101','Through-Comment-ID: 100')
    Assert-True ($null -eq (Get-PushedDispatchReceipt $receiptName $dispatch $key $revision)) 'stale watermark rejected'
    Publish-Receipt (@($lines) + @('Inspected-Comment-Count: 101'))
    Assert-True ($null -eq (Get-PushedDispatchReceipt $receiptName $dispatch $key $revision)) 'duplicate attestation rejected'
    Publish-Receipt ($lines | Where-Object { $_ -notmatch '^Inspected-Comment-Count:' })
    Assert-True ($null -eq (Get-PushedDispatchReceipt $receiptName $dispatch $key $revision)) 'missing attestation rejected'
    Publish-Receipt $lines
    $valid = Get-PushedDispatchReceipt $receiptName $dispatch $key $revision
    Assert-True ($valid.State -eq 'PR_OPEN') 'valid pushed receipt accepted'
    Assert-True ($null -eq (Get-PushedDispatchReceipt $receiptName 'other' $key $revision)) 'other dispatch rejected'
    Assert-True ($null -eq (Get-PushedDispatchReceipt $receiptName $dispatch 'example/other#1' $revision)) 'other repository rejected'
    Run-Git -C $RepoPath mv $receiptName $ackName
    Run-Git -C $RepoPath commit -m 'fixture acknowledgement'
    Run-Git -C $RepoPath push origin HEAD:refs/heads/fixture
    Assert-True ((Get-PushedDispatchReceipt $receiptName $dispatch $key $revision).State -eq 'PR_OPEN') 'unchanged acknowledged receipt accepted'
    Add-Content -LiteralPath $ackPath -Value 'modified acknowledgement'
    Run-Git -C $RepoPath add -- $ackName
    Run-Git -C $RepoPath commit -m 'fixture modified acknowledgement'
    Run-Git -C $RepoPath push origin HEAD:refs/heads/fixture
    Assert-True ($null -eq (Get-PushedDispatchReceipt $receiptName $dispatch $key $revision)) 'modified acknowledgement rejected'
    $StateDirectory = Join-Path $root 'state'
    New-Item -ItemType Directory -Path $StateDirectory | Out-Null
    $statePath = Join-Path $StateDirectory 'state.json'
    $heartbeatPath = Join-Path $StateDirectory 'heartbeat.json'
    $taskName = 'fixture'
    Write-Heartbeat @{current_task='fixture#1';completed_issue_updates=@{'fixture#2'='2026-01-01T00:00:00Z'}}
    Write-Heartbeat @{worker_state='idle'}
    $saved = Read-State
    Assert-True ($saved.current_task -eq 'fixture#1' -and $saved.completed_issue_updates.'fixture#2' -eq '2026-01-01T00:00:00Z') 'state update preserves lease and completion'
    'not JSON' | Set-Content -LiteralPath $statePath
    Assert-Throws { Write-Heartbeat @{worker_state='idle'} } 'corrupt state not reset'
    Assert-True ((Get-Content -LiteralPath $statePath -Raw).Trim() -eq 'not JSON') 'corrupt state bytes preserved'
} finally {
    Remove-Item -LiteralPath $root -Recurse -Force
}
