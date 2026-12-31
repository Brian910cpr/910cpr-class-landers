[CmdletBinding()]
param(
    [string]$RepoPath = 'E:\GitHub\910cpr-class-landers',
    [string]$StateDirectory = "$env:LOCALAPPDATA\910CPR\CodexWake",
    [int]$LeaseMinutes = 90,
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$taskName = '910CPR Codex Wake'
$queueRepository = 'Brian910cpr/910cpr-private-operations'
$heartbeatPath = Join-Path $RepoPath 'ops\handoff\codex_heartbeat.json'
$statePath = Join-Path $StateDirectory 'state.json'
$lockPath = Join-Path $StateDirectory 'worker.lock'
$logPath = Join-Path $StateDirectory 'worker.log'
New-Item -ItemType Directory -Force -Path $StateDirectory | Out-Null
New-Item -ItemType Directory -Force -Path (Split-Path $heartbeatPath) | Out-Null

function Read-State {
    if (-not (Test-Path -LiteralPath $statePath)) { return @{} }
    try {
        $object = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        $result = @{}
        foreach ($property in $object.PSObject.Properties) { $result[$property.Name] = $property.Value }
        return $result
    }
    catch { return @{} }
}

function Write-Heartbeat([hashtable]$Values) {
    $prior = Read-State
    foreach ($key in $Values.Keys) { $prior[$key] = $Values[$key] }
    $prior['worker_name'] = $taskName
    $prior['repo_path'] = $RepoPath
    $json = $prior | ConvertTo-Json -Depth 6
    $json | Set-Content -LiteralPath $statePath -Encoding utf8
    $json | Set-Content -LiteralPath $heartbeatPath -Encoding utf8
}

function Get-IssueUpdateKey($Value) {
    return ([datetimeoffset]$Value).ToUniversalTime().ToString('o')
}


# A local commit, old receipt, or exit code alone cannot consume a queue update.
function Get-PushedDispatchReceipt([string]$ReceiptName, [string]$DispatchId, [string]$IssueKey) {
    $oldPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $fetch = & git -C $RepoPath fetch --prune origin 2>&1
        if ($LASTEXITCODE -ne 0) { throw 'Receipt verification fetch failed' }
        $remoteHeads = @(& git -C $RepoPath ls-remote --heads origin 2>&1)
        if ($LASTEXITCODE -ne 0) { throw 'Receipt remote head verification failed' }
        $acknowledgedName = $ReceiptName -creplace '^Codex_Reply_', 'Codex_Read_'
        # Examine all receipt-path history, not just the newest commit across
        # branches. A divergent invalid receipt must not hide a valid pushed one.
        $receiptCommits = @(& git -C $RepoPath log --remotes=origin --format=%H -- $ReceiptName $acknowledgedName 2>$null)
        if ($LASTEXITCODE -ne 0) { throw 'Receipt history lookup failed' }
        if ($receiptCommits.Count -eq 0) { return $null }
        $candidateHeads = @()
        foreach ($receiptCommit in ($receiptCommits | Select-Object -Unique)) {
            if ($receiptCommit -notmatch '^[0-9a-f]{40,64}
        $remoteHashes = @($remoteHeads | ForEach-Object { ([string]$_ -split '\s+')[0] })
        foreach ($candidate in ($candidateHeads | Select-Object -Unique)) {
            if ($candidate -notmatch '^[0-9a-f]{40,64}$' -or $remoteHashes -notcontains $candidate) { continue }
            $receiptLines = @(& git -C $RepoPath show "$($candidate):$ReceiptName" 2>$null)
            $replyExists = ($LASTEXITCODE -eq 0)
            $ackLines = @(& git -C $RepoPath show "$($candidate):$acknowledgedName" 2>$null)
            $ackExists = ($LASTEXITCODE -eq 0)
            if ($replyExists -and $ackExists) { continue }
            if (-not $replyExists) {
                if (-not $ackExists) { continue }
                # The supervisor may acknowledge a receipt before the worker exits.
                # Require the unchanged original blob in the same remote history;
                # a manufactured or modified acknowledgement is not a receipt.
                $ackBlob = (& git -C $RepoPath rev-parse "$($candidate):$acknowledgedName" 2>$null)
                if ($LASTEXITCODE -ne 0 -or -not $ackBlob) { continue }
                $replyHistory = @(& git -C $RepoPath log --format=%H --diff-filter=AM --no-renames $candidate -- $ReceiptName 2>$null)
                if ($LASTEXITCODE -ne 0) { continue }
                $originalProven = $false
                foreach ($priorCommit in $replyHistory) {
                    $priorBlob = (& git -C $RepoPath rev-parse "$($priorCommit):$ReceiptName" 2>$null)
                    if ($LASTEXITCODE -eq 0 -and $priorBlob -ceq $ackBlob) {
                        $originalProven = $true
                        break
                    }
                }
                if (-not $originalProven) { continue }
                $receiptLines = $ackLines
            }
            if ($receiptLines -cnotcontains "Dispatch-ID: $DispatchId" -or $receiptLines -cnotcontains "Assignment: $IssueKey") { continue }
            $states = @($receiptLines | Where-Object { $_ -cmatch '^Work-item state: (IN_PROGRESS|BLOCKED|PR_OPEN|MERGED|DEPLOYED|VERIFIED)$' })
            if ($states.Count -ne 1) { continue }
            return [pscustomobject]@{ State = ($states[0] -replace '^Work-item state: ', ''); RemoteSha = $candidate }
        }
        return $null
    } finally {
        $ErrorActionPreference = $oldPreference
    }
}

$lockStream = $null
try {
    $lockStream = [System.IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
} catch {
    exit 0
}

try {
    $now = Get-Date
    $next = $now.AddMinutes(15)
    Write-Heartbeat @{ last_check_at = $now.ToString('o'); worker_state = 'working'; next_check_due = $next.ToString('o'); blocked_reason = $null }

    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $fetchOutput = & git -C $RepoPath fetch --prune origin 2>&1
    $fetchExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($fetchExitCode -ne 0) { throw "git fetch failed: $($fetchOutput -join ' ')" }
    $lastCommit = (& git -C $RepoPath rev-parse HEAD).Trim()

    # Verify the authoritative destination before reading or dispatching.
    $queueMetadata = & gh repo view $queueRepository --json nameWithOwner,visibility 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Authoritative queue unavailable' }
    $queueInfo = ConvertFrom-Json -InputObject ($queueMetadata -join [Environment]::NewLine)
    if ($queueInfo.visibility -ne 'PRIVATE' -or $queueInfo.nameWithOwner -ne $queueRepository) {
        throw 'Authoritative queue identity or visibility mismatch'
    }
    $issuesJson = & gh issue list --repo $queueRepository --state open --search '[CODEX] in:title' --limit 100 --json number,title,url,updatedAt 2>&1
    if ($LASTEXITCODE -ne 0) { throw "GitHub queue read failed: $($issuesJson -join ' ')" }
    $parsedIssues = ConvertFrom-Json -InputObject ($issuesJson -join [Environment]::NewLine)
    $issues = @()
    foreach ($issue in $parsedIssues) { $issues += $issue }
    $state = Read-State
    $completedIssueUpdates = @{}
    if ($state.completed_issue_updates) {
        foreach ($property in $state.completed_issue_updates.PSObject.Properties) {
            $completedIssueUpdates[$property.Name] = Get-IssueUpdateKey $property.Value
        }
    }
    $eligible = @($issues | Where-Object {
        if ($_.title -notmatch '^\[CODEX\]') { return $false }
        $completedAtUpdate = $completedIssueUpdates["$queueRepository#$($_.number)"]
        return (-not $completedAtUpdate) -or ($completedAtUpdate -ne (Get-IssueUpdateKey $_.updatedAt))
    } | Sort-Object @{ Expression = {
        # Explicit urgent P0 marker wins only within the ordinary unleased queue.
        if ($_.title -match '\bP0\b' -and $_.title -match '\[TONIGHT\]') { -1 }
        elseif ($_.title -match '\bP0\b') { 0 } elseif ($_.title -match '\bP1\b') { 1 } else { 2 }
    } }, number)

    $currentTask = $state.current_task
    $lastDispatch = if ($state.last_dispatch_at) { [datetimeoffset]::Parse($state.last_dispatch_at) } else { $null }
    $leaseActive = $currentTask -and $lastDispatch -and (([datetimeoffset]::Now - $lastDispatch).TotalMinutes -lt $LeaseMinutes)
    $preferredTask = $state.preferred_task
    $selected = if ($preferredTask) {
        $eligible | Where-Object { "$queueRepository#$($_.number)" -eq [string]$preferredTask } | Select-Object -First 1
    } else { $null }
    if (-not $selected) { $selected = $eligible | Select-Object -First 1 }

    if ($CheckOnly -or $leaseActive -or -not $selected) {
        $reason = if ($CheckOnly) { 'check_only' } elseif ($leaseActive) { 'active_dispatch_lease' } else { 'queue_empty' }
        Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); worker_state = 'idle'; current_task = $currentTask; last_commit = $lastCommit; next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $reason; queue_count = $eligible.Count }
        exit 0
    }

    $codex = (Get-Command codex.exe -ErrorAction Stop).Source
    $issueNumber = [int]$selected.number
    $issueKey = "$queueRepository#$issueNumber"
    $dispatchId = [guid]::NewGuid().ToString('N')
    $requiredReceipt = "Codex_Reply_Dispatch_${issueNumber}_${dispatchId}.md"
    $prompt = @"
Work GitHub issue #$issueNumber in $queueRepository. Read the full private issue, docs/CODEX_INSTRUCTIONS.md, repository AGENTS.md and CODEX_HANDOFF_PROTOCOL.md first. Keep detailed operational instructions and findings in the private tracker. The checkout at E:\GitHub\910cpr-class-landers may contain unrelated dirty work: preserve it and use a separate named codex/ branch/worktree when needed. Follow issue dependencies and safety gates, validate proportionately, commit and push only your intended files, and write the required unique repository-root Codex_Reply_*.md receipt. If blocked, record the exact blocker in that receipt and continue unrelated eligible backend work when safe.

For this dispatch, write the exact repository-root receipt $requiredReceipt on the code branch you push to origin. Include these three plain-text lines (substitute exactly one allowed state for STATE):
Dispatch-ID: $dispatchId
Assignment: $issueKey
Work-item state: STATE
Allowed states: IN_PROGRESS, BLOCKED, PR_OPEN, MERGED, DEPLOYED, VERIFIED. Keep receipt content safe for the repository visibility; detailed operational findings belong only in the private issue. Push before exiting, even if blocked. Never use ops/handoff/next_task.md.
"@
    Write-Heartbeat @{ last_dispatch_at = (Get-Date).ToString('o'); last_launch_status = 'started'; last_launch_issue = $issueKey; last_dispatch_id = $dispatchId; last_receipt_name = $requiredReceipt; last_launch_command = 'codex.exe'; worker_state = 'working'; current_task = $issueKey; blocked_reason = $null; last_commit = $lastCommit; queue_count = $eligible.Count }
    "$(Get-Date -Format o) dispatching issue $issueKey" | Add-Content -LiteralPath $logPath
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $codex -a never exec -C $RepoPath -s danger-full-access $prompt *>> $logPath
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($exitCode -ne 0) { throw "Codex exited with code $exitCode" }
    $receipt = Get-PushedDispatchReceipt $requiredReceipt $dispatchId $issueKey
    if (-not $receipt) { throw 'Codex exit unproven: no matching pushed dispatch receipt' }
    if ($receipt.State -in @('IN_PROGRESS', 'BLOCKED')) {
        # Retain the existing bounded lease for nonterminal work; do not consume its update.
        Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); last_launch_status = 'receipt_nonterminal'; last_launch_completed_at = (Get-Date).ToString('o'); last_launch_exit_code = $exitCode; last_receipt_state = $receipt.State; last_receipt_remote_sha = $receipt.RemoteSha; worker_state = 'idle'; next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $receipt.State }
        exit 0
    }
    # This acknowledges dispatch delivery, not production health or issue closure.
    $completedIssueUpdates[$issueKey] = Get-IssueUpdateKey $selected.updatedAt
    Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); last_launch_status = 'receipt_confirmed'; last_receipt_state = $receipt.State; last_receipt_remote_sha = $receipt.RemoteSha; last_launch_completed_at = (Get-Date).ToString('o'); last_launch_exit_code = $exitCode; worker_state = 'idle'; current_task = $null; preferred_task = $null; last_completed_task = $issueKey; completed_issue_updates = $completedIssueUpdates; last_commit = ((& git -C $RepoPath rev-parse HEAD).Trim()); next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $null }
} catch {
    $_ | Out-String | Add-Content -LiteralPath $logPath
    Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); last_launch_status = 'failed'; last_launch_completed_at = (Get-Date).ToString('o'); last_launch_exit_code = $LASTEXITCODE; worker_state = 'error'; next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $_.Exception.Message }
    exit 1
} finally {
    if ($lockStream) { $lockStream.Dispose() }
}
) { throw 'Invalid receipt history identity' }
            $heads = @(& git -C $RepoPath for-each-ref "--contains=$receiptCommit" '--format=%(objectname)' refs/remotes/origin 2>$null)
            if ($LASTEXITCODE -ne 0) { throw 'Receipt candidate lookup failed' }
            $candidateHeads += $heads
        }
        $remoteHashes = @($remoteHeads | ForEach-Object { ([string]$_ -split '\s+')[0] })
        foreach ($candidate in ($candidateHeads | Select-Object -Unique)) {
            if ($candidate -notmatch '^[0-9a-f]{40,64}$' -or $remoteHashes -notcontains $candidate) { continue }
            $receiptLines = @(& git -C $RepoPath show "$($candidate):$ReceiptName" 2>$null)
            $replyExists = ($LASTEXITCODE -eq 0)
            $ackLines = @(& git -C $RepoPath show "$($candidate):$acknowledgedName" 2>$null)
            $ackExists = ($LASTEXITCODE -eq 0)
            if ($replyExists -and $ackExists) { continue }
            if (-not $replyExists) {
                if (-not $ackExists) { continue }
                # The supervisor may acknowledge a receipt before the worker exits.
                # Require the unchanged original blob in the same remote history;
                # a manufactured or modified acknowledgement is not a receipt.
                $ackBlob = (& git -C $RepoPath rev-parse "$($candidate):$acknowledgedName" 2>$null)
                if ($LASTEXITCODE -ne 0 -or -not $ackBlob) { continue }
                $replyHistory = @(& git -C $RepoPath log --format=%H --diff-filter=AM --no-renames $candidate -- $ReceiptName 2>$null)
                if ($LASTEXITCODE -ne 0) { continue }
                $originalProven = $false
                foreach ($priorCommit in $replyHistory) {
                    $priorBlob = (& git -C $RepoPath rev-parse "$($priorCommit):$ReceiptName" 2>$null)
                    if ($LASTEXITCODE -eq 0 -and $priorBlob -ceq $ackBlob) {
                        $originalProven = $true
                        break
                    }
                }
                if (-not $originalProven) { continue }
                $receiptLines = $ackLines
            }
            if ($receiptLines -cnotcontains "Dispatch-ID: $DispatchId" -or $receiptLines -cnotcontains "Assignment: $IssueKey") { continue }
            $states = @($receiptLines | Where-Object { $_ -cmatch '^Work-item state: (IN_PROGRESS|BLOCKED|PR_OPEN|MERGED|DEPLOYED|VERIFIED)$' })
            if ($states.Count -ne 1) { continue }
            return [pscustomobject]@{ State = ($states[0] -replace '^Work-item state: ', ''); RemoteSha = $candidate }
        }
        return $null
    } finally {
        $ErrorActionPreference = $oldPreference
    }
}

$lockStream = $null
try {
    $lockStream = [System.IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
} catch {
    exit 0
}

try {
    $now = Get-Date
    $next = $now.AddMinutes(15)
    Write-Heartbeat @{ last_check_at = $now.ToString('o'); worker_state = 'working'; next_check_due = $next.ToString('o'); blocked_reason = $null }

    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $fetchOutput = & git -C $RepoPath fetch --prune origin 2>&1
    $fetchExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($fetchExitCode -ne 0) { throw "git fetch failed: $($fetchOutput -join ' ')" }
    $lastCommit = (& git -C $RepoPath rev-parse HEAD).Trim()

    # Verify the authoritative destination before reading or dispatching.
    $queueMetadata = & gh repo view $queueRepository --json nameWithOwner,visibility 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Authoritative queue unavailable' }
    $queueInfo = ConvertFrom-Json -InputObject ($queueMetadata -join [Environment]::NewLine)
    if ($queueInfo.visibility -ne 'PRIVATE' -or $queueInfo.nameWithOwner -ne $queueRepository) {
        throw 'Authoritative queue identity or visibility mismatch'
    }
    $issuesJson = & gh issue list --repo $queueRepository --state open --search '[CODEX] in:title' --limit 100 --json number,title,url,updatedAt 2>&1
    if ($LASTEXITCODE -ne 0) { throw "GitHub queue read failed: $($issuesJson -join ' ')" }
    $parsedIssues = ConvertFrom-Json -InputObject ($issuesJson -join [Environment]::NewLine)
    $issues = @()
    foreach ($issue in $parsedIssues) { $issues += $issue }
    $state = Read-State
    $completedIssueUpdates = @{}
    if ($state.completed_issue_updates) {
        foreach ($property in $state.completed_issue_updates.PSObject.Properties) {
            $completedIssueUpdates[$property.Name] = Get-IssueUpdateKey $property.Value
        }
    }
    $eligible = @($issues | Where-Object {
        if ($_.title -notmatch '^\[CODEX\]') { return $false }
        $completedAtUpdate = $completedIssueUpdates["$queueRepository#$($_.number)"]
        return (-not $completedAtUpdate) -or ($completedAtUpdate -ne (Get-IssueUpdateKey $_.updatedAt))
    } | Sort-Object @{ Expression = {
        # Explicit urgent P0 marker wins only within the ordinary unleased queue.
        if ($_.title -match '\bP0\b' -and $_.title -match '\[TONIGHT\]') { -1 }
        elseif ($_.title -match '\bP0\b') { 0 } elseif ($_.title -match '\bP1\b') { 1 } else { 2 }
    } }, number)

    $currentTask = $state.current_task
    $lastDispatch = if ($state.last_dispatch_at) { [datetimeoffset]::Parse($state.last_dispatch_at) } else { $null }
    $leaseActive = $currentTask -and $lastDispatch -and (([datetimeoffset]::Now - $lastDispatch).TotalMinutes -lt $LeaseMinutes)
    $preferredTask = $state.preferred_task
    $selected = if ($preferredTask) {
        $eligible | Where-Object { "$queueRepository#$($_.number)" -eq [string]$preferredTask } | Select-Object -First 1
    } else { $null }
    if (-not $selected) { $selected = $eligible | Select-Object -First 1 }

    if ($CheckOnly -or $leaseActive -or -not $selected) {
        $reason = if ($CheckOnly) { 'check_only' } elseif ($leaseActive) { 'active_dispatch_lease' } else { 'queue_empty' }
        Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); worker_state = 'idle'; current_task = $currentTask; last_commit = $lastCommit; next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $reason; queue_count = $eligible.Count }
        exit 0
    }

    $codex = (Get-Command codex.exe -ErrorAction Stop).Source
    $issueNumber = [int]$selected.number
    $issueKey = "$queueRepository#$issueNumber"
    $dispatchId = [guid]::NewGuid().ToString('N')
    $requiredReceipt = "Codex_Reply_Dispatch_${issueNumber}_${dispatchId}.md"
    $prompt = @"
Work GitHub issue #$issueNumber in $queueRepository. Read the full private issue, docs/CODEX_INSTRUCTIONS.md, repository AGENTS.md and CODEX_HANDOFF_PROTOCOL.md first. Keep detailed operational instructions and findings in the private tracker. The checkout at E:\GitHub\910cpr-class-landers may contain unrelated dirty work: preserve it and use a separate named codex/ branch/worktree when needed. Follow issue dependencies and safety gates, validate proportionately, commit and push only your intended files, and write the required unique repository-root Codex_Reply_*.md receipt. If blocked, record the exact blocker in that receipt and continue unrelated eligible backend work when safe.

For this dispatch, write the exact repository-root receipt $requiredReceipt on the code branch you push to origin. Include these three plain-text lines (substitute exactly one allowed state for STATE):
Dispatch-ID: $dispatchId
Assignment: $issueKey
Work-item state: STATE
Allowed states: IN_PROGRESS, BLOCKED, PR_OPEN, MERGED, DEPLOYED, VERIFIED. Keep receipt content safe for the repository visibility; detailed operational findings belong only in the private issue. Push before exiting, even if blocked. Never use ops/handoff/next_task.md.
"@
    Write-Heartbeat @{ last_dispatch_at = (Get-Date).ToString('o'); last_launch_status = 'started'; last_launch_issue = $issueKey; last_dispatch_id = $dispatchId; last_receipt_name = $requiredReceipt; last_launch_command = 'codex.exe'; worker_state = 'working'; current_task = $issueKey; blocked_reason = $null; last_commit = $lastCommit; queue_count = $eligible.Count }
    "$(Get-Date -Format o) dispatching issue $issueKey" | Add-Content -LiteralPath $logPath
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $codex -a never exec -C $RepoPath -s danger-full-access $prompt *>> $logPath
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($exitCode -ne 0) { throw "Codex exited with code $exitCode" }
    $receipt = Get-PushedDispatchReceipt $requiredReceipt $dispatchId $issueKey
    if (-not $receipt) { throw 'Codex exit unproven: no matching pushed dispatch receipt' }
    if ($receipt.State -in @('IN_PROGRESS', 'BLOCKED')) {
        # Retain the existing bounded lease for nonterminal work; do not consume its update.
        Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); last_launch_status = 'receipt_nonterminal'; last_launch_completed_at = (Get-Date).ToString('o'); last_launch_exit_code = $exitCode; last_receipt_state = $receipt.State; last_receipt_remote_sha = $receipt.RemoteSha; worker_state = 'idle'; next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $receipt.State }
        exit 0
    }
    # This acknowledges dispatch delivery, not production health or issue closure.
    $completedIssueUpdates[$issueKey] = Get-IssueUpdateKey $selected.updatedAt
    Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); last_launch_status = 'receipt_confirmed'; last_receipt_state = $receipt.State; last_receipt_remote_sha = $receipt.RemoteSha; last_launch_completed_at = (Get-Date).ToString('o'); last_launch_exit_code = $exitCode; worker_state = 'idle'; current_task = $null; preferred_task = $null; last_completed_task = $issueKey; completed_issue_updates = $completedIssueUpdates; last_commit = ((& git -C $RepoPath rev-parse HEAD).Trim()); next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $null }
} catch {
    $_ | Out-String | Add-Content -LiteralPath $logPath
    Write-Heartbeat @{ last_check_at = (Get-Date).ToString('o'); last_launch_status = 'failed'; last_launch_completed_at = (Get-Date).ToString('o'); last_launch_exit_code = $LASTEXITCODE; worker_state = 'error'; next_check_due = (Get-Date).AddMinutes(15).ToString('o'); blocked_reason = $_.Exception.Message }
    exit 1
} finally {
    if ($lockStream) { $lockStream.Dispose() }
}
