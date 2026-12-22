#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$SkipCodex,
    [switch]$SkipLint,
    [switch]$ExportT3,
    [switch]$RestoreT3
)

$ErrorActionPreference = 'Stop'

$repoRoot = $PSScriptRoot
$skillsTarget = Join-Path $repoRoot 'skills'
$antigravitySkillsTarget = Join-Path $repoRoot 'skills-antigravity'
$codexSkillsTarget = Join-Path $repoRoot 'skills-codex'
$agentsMdTarget = Join-Path $repoRoot 'AGENTS.md'
$antigravityOverride = Join-Path $repoRoot 'overrides\antigravity.md'
$codexOverride = Join-Path $repoRoot 'overrides\codex.md'

if (-not (Test-Path -LiteralPath $skillsTarget -PathType Container)) {
    throw "Missing skills directory at $skillsTarget"
}
if (-not (Test-Path -LiteralPath $agentsMdTarget -PathType Leaf)) {
    throw "Missing AGENTS.md at $agentsMdTarget"
}

Add-Type -AssemblyName Microsoft.VisualBasic

function Move-ToRecycleBin {
    param([Parameter(Mandatory = $true)][string]$Path, [switch]$IsDirectory)
    if ($IsDirectory) {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory(
            $Path,
            [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
            [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin
        )
    } else {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile(
            $Path,
            [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
            [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin
        )
    }
}

function Ensure-DirectoryJunction {
    param(
        [Parameter(Mandatory = $true)][string]$LinkPath,
        [Parameter(Mandatory = $true)][string]$TargetPath
    )

    $parentDir = Split-Path -Path $LinkPath -Parent
    if (-not (Test-Path -LiteralPath $parentDir -PathType Container)) {
        New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
    }

    $normalizedTarget = [System.IO.Path]::GetFullPath($TargetPath).TrimEnd('\')

    if (Test-Path -LiteralPath $LinkPath) {
        $item = Get-Item -LiteralPath $LinkPath -Force
        $isReparse = ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        if ($isReparse) {
            $currentTarget = $null
            if ($item.Target) {
                $firstTarget = @($item.Target)[0]
                if ($firstTarget) {
                    $currentTarget = [System.IO.Path]::GetFullPath($firstTarget).TrimEnd('\')
                }
            }
            if ($currentTarget -eq $normalizedTarget) {
                Write-Host "OK junction: $LinkPath -> $normalizedTarget"
                return
            }
            [System.IO.Directory]::Delete($LinkPath, $false)
        } else {
            Write-Host "Recycling existing directory: $LinkPath"
            Move-ToRecycleBin -Path $LinkPath -IsDirectory
        }
    }

    $out = cmd /c mklink /J "`"$LinkPath`"" "`"$normalizedTarget`"" 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create junction $LinkPath -> $normalizedTarget`: $out"
    }
    Write-Host "Created junction: $LinkPath -> $normalizedTarget"
}

function Ensure-FileHardlink {
    param(
        [Parameter(Mandatory = $true)][string]$LinkPath,
        [Parameter(Mandatory = $true)][string]$TargetPath
    )

    $parentDir = Split-Path -Path $LinkPath -Parent
    if (-not (Test-Path -LiteralPath $parentDir -PathType Container)) {
        New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
    }

    $normalizedLink = [System.IO.Path]::GetFullPath($LinkPath)
    $normalizedTarget = [System.IO.Path]::GetFullPath($TargetPath)

    if (Test-Path -LiteralPath $normalizedLink) {
        $siblings = & fsutil hardlink list $normalizedTarget 2>$null
        $linkRelative = $normalizedLink.Substring([System.IO.Path]::GetPathRoot($normalizedLink).Length - 1)
        $alreadyLinked = $false
        foreach ($line in $siblings) {
            if ($line.Trim().Equals($linkRelative, [System.StringComparison]::OrdinalIgnoreCase)) {
                $alreadyLinked = $true
                break
            }
        }
        if ($alreadyLinked) {
            Write-Host "OK hardlink: $normalizedLink -> $normalizedTarget"
            return
        }
        Write-Host "Recycling existing file: $normalizedLink"
        Move-ToRecycleBin -Path $normalizedLink
    }

    $out = cmd /c mklink /H "`"$normalizedLink`"" "`"$normalizedTarget`"" 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create hardlink $normalizedLink -> $normalizedTarget`: $out"
    }
    Write-Host "Created hardlink: $normalizedLink -> $normalizedTarget"
}

function Write-ComposedFile {
    param(
        [Parameter(Mandatory = $true)][string]$TargetPath,
        [Parameter(Mandatory = $true)][string[]]$SourcePaths,
        [Parameter(Mandatory = $true)][string]$HeaderComment
    )

    $parentDir = Split-Path -Path $TargetPath -Parent
    if (-not (Test-Path -LiteralPath $parentDir -PathType Container)) {
        New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
    }

    $parts = @($HeaderComment)
    foreach ($src in $SourcePaths) {
        if (Test-Path -LiteralPath $src -PathType Leaf) {
            $parts += [System.IO.File]::ReadAllText($src, [System.Text.Encoding]::UTF8).Trim()
        }
    }
    $content = ($parts -join "`r`n`r`n") + "`r`n"

    # Always remove an existing file/hardlink before writing so source hardlinks are never overwritten.
    if (Test-Path -LiteralPath $TargetPath) {
        Remove-Item -LiteralPath $TargetPath -Force
    }
    [System.IO.File]::WriteAllText($TargetPath, $content, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Composed: $TargetPath"
}

function Invoke-PythonScript {
    param(
        [Parameter(Mandatory = $true)][string]$ScriptPath,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $python312 = 'C:\Users\E\AppData\Local\Programs\Python\Python312\python.exe'
    if (Test-Path -LiteralPath $python312 -PathType Leaf) {
        & $python312 -B $ScriptPath @Arguments
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -B $ScriptPath @Arguments
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -B $ScriptPath @Arguments
    } else {
        throw "Python 3 not found to run $ScriptPath"
    }
    if ($LASTEXITCODE -ne 0) {
        throw "$ScriptPath exited with code $LASTEXITCODE"
    }
}

function Sync-PerSkillJunctions {
    param(
        [Parameter(Mandatory = $true)][string]$RootDir,
        [Parameter(Mandatory = $true)][string[]]$SourceDirs,
        [Parameter(Mandatory = $true)][string]$OwnedPrefix,
        [switch]$PreserveUnmanaged
    )

    $normalizedPrefix = [System.IO.Path]::GetFullPath($OwnedPrefix).TrimEnd('\') + '\'
    $desired = [System.Collections.Hashtable]::new([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($srcDir in $SourceDirs) {
        if ($srcDir -and (Test-Path -LiteralPath $srcDir -PathType Container)) {
            Get-ChildItem -LiteralPath $srcDir -Directory | ForEach-Object {
                $desired[$_.Name] = [System.IO.Path]::GetFullPath($_.FullName).TrimEnd('\')
            }
        }
    }

    if (Test-Path -LiteralPath $RootDir) {
        $rootItem = Get-Item -LiteralPath $RootDir -Force
        $rootIsReparse = ($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        if ($rootIsReparse) {
            if ($PreserveUnmanaged) {
                throw "Refusing to modify $RootDir because it is an unmanaged reparse point."
            }
            [System.IO.Directory]::Delete($RootDir, $false)
            New-Item -ItemType Directory -Path $RootDir -Force | Out-Null
        }
    } else {
        if ($desired.Count -eq 0 -and $PreserveUnmanaged) {
            return
        }
        New-Item -ItemType Directory -Path $RootDir -Force | Out-Null
    }

    # Prune only stale or changed junctions whose target lives under $OwnedPrefix.
    Get-ChildItem -LiteralPath $RootDir -Force | ForEach-Object {
        $isReparse = ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        if (-not $isReparse) {
            return
        }
        $firstTarget = if ($_.Target) { @($_.Target)[0] } else { $null }
        if (-not $firstTarget) {
            return
        }
        $resolvedTarget = [System.IO.Path]::GetFullPath($firstTarget).TrimEnd('\')
        if ($resolvedTarget.StartsWith($normalizedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            $wanted = $desired[$_.Name]
            if (-not $wanted -or -not $resolvedTarget.Equals($wanted, [System.StringComparison]::OrdinalIgnoreCase)) {
                [System.IO.Directory]::Delete($_.FullName, $false)
                Write-Host "Pruned stale skill junction: $($_.FullName)"
            }
        }
    }

    foreach ($entry in ($desired.GetEnumerator() | Sort-Object Key)) {
        $linkPath = Join-Path $RootDir $entry.Key
        if (Test-Path -LiteralPath $linkPath) {
            $existing = Get-Item -LiteralPath $linkPath -Force
            $existingIsReparse = ($existing.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
            if (-not $existingIsReparse) {
                throw "Skill collision at $linkPath (unmanaged directory exists). Remove or move it manually before linking."
            }
        }
        Ensure-DirectoryJunction -LinkPath $linkPath -TargetPath $entry.Value
    }
}

$agentsSkills = Join-Path $HOME '.agents\skills'
$geminiSkills = Join-Path $HOME '.gemini\config\skills'
$verifiedJunctions = @($agentsSkills)
Ensure-DirectoryJunction -LinkPath $agentsSkills -TargetPath $skillsTarget

$hasAntigravitySkills = (Test-Path -LiteralPath $antigravitySkillsTarget -PathType Container) -and
    (@(Get-ChildItem -LiteralPath $antigravitySkillsTarget -Directory).Count -gt 0)

if ($hasAntigravitySkills) {
    Sync-PerSkillJunctions -RootDir $geminiSkills -SourceDirs @($skillsTarget, $antigravitySkillsTarget) -OwnedPrefix $repoRoot
} else {
    Ensure-DirectoryJunction -LinkPath $geminiSkills -TargetPath $skillsTarget
    $verifiedJunctions += $geminiSkills
}

$antigravityHeader = '<!-- Composed by agent-sync/setup-links.ps1 from AGENTS.md + overrides/antigravity.md; edit source files in agent-sync. -->'
$antigravitySources = @($agentsMdTarget, $antigravityOverride)
$writtenRuleFiles = @()

$geminiAgentsMd = Join-Path $HOME '.gemini\config\AGENTS.md'
Write-ComposedFile -TargetPath $geminiAgentsMd -SourcePaths $antigravitySources -HeaderComment $antigravityHeader
$writtenRuleFiles += $geminiAgentsMd

$t3AgyRoot = Join-Path $HOME '.t3\userdata\providers\antigravity'
if (Test-Path -LiteralPath $t3AgyRoot -PathType Container) {
    Get-ChildItem -LiteralPath $t3AgyRoot -Directory | ForEach-Object {
        $cfgDir = Join-Path $_.FullName 'config'
        if (Test-Path -LiteralPath $cfgDir -PathType Container) {
            $t3SkillsLink = Join-Path $cfgDir 'skills'
            Ensure-DirectoryJunction -LinkPath $t3SkillsLink -TargetPath $geminiSkills
            $verifiedJunctions += $t3SkillsLink

            $t3AgentsMd = Join-Path $cfgDir 'AGENTS.md'
            Write-ComposedFile -TargetPath $t3AgentsMd -SourcePaths $antigravitySources -HeaderComment $antigravityHeader
            $writtenRuleFiles += $t3AgentsMd
        }
    }
}

$piAgentDir = Join-Path $HOME '.pi\agent'
if (Test-Path -LiteralPath $piAgentDir -PathType Container) {
    $piAgentsMd = Join-Path $piAgentDir 'AGENTS.md'
    Ensure-FileHardlink -LinkPath $piAgentsMd -TargetPath $agentsMdTarget
    $writtenRuleFiles += $piAgentsMd

    $piExtSrcDir = Join-Path $repoRoot 'pi-extensions'
    if (Test-Path -LiteralPath $piExtSrcDir -PathType Container) {
        $piExtDstDir = Join-Path $piAgentDir 'extensions'
        if (-not (Test-Path -LiteralPath $piExtDstDir)) {
            New-Item -ItemType Directory -Path $piExtDstDir -Force | Out-Null
        }
        Get-ChildItem -LiteralPath $piExtSrcDir -File | ForEach-Object {
            Ensure-FileHardlink -LinkPath (Join-Path $piExtDstDir $_.Name) -TargetPath $_.FullName
        }
    }
}

$claudeDir = Join-Path $HOME '.claude'
if (Test-Path -LiteralPath $claudeDir -PathType Container) {
    $claudeSkillsDir = Join-Path $claudeDir 'skills'
    Sync-PerSkillJunctions -RootDir $claudeSkillsDir -SourceDirs @($skillsTarget) -OwnedPrefix $repoRoot -PreserveUnmanaged

    $claudeMd = Join-Path $claudeDir 'CLAUDE.md'
    Ensure-FileHardlink -LinkPath $claudeMd -TargetPath $agentsMdTarget
    $writtenRuleFiles += $claudeMd
}

$mcpsManifest = Join-Path $repoRoot 'mcps.json'
$codexConfigToml = Join-Path $HOME '.codex\config.toml'

if (-not $SkipCodex) {
    $codexSkillsDir = Join-Path $HOME '.codex\skills'
    Sync-PerSkillJunctions -RootDir $codexSkillsDir -SourceDirs @($codexSkillsTarget) -OwnedPrefix $codexSkillsTarget -PreserveUnmanaged

    $codexHeader = '<!-- Composed by agent-sync/setup-links.ps1 from AGENTS.md + overrides/codex.md; edit source files in agent-sync. -->'
    $codexAgentsMd = Join-Path $HOME '.codex\AGENTS.md'
    Write-ComposedFile -TargetPath $codexAgentsMd -SourcePaths @($agentsMdTarget, $codexOverride) -HeaderComment $codexHeader
    $writtenRuleFiles += $codexAgentsMd

    $syncMcpsScript = Join-Path $repoRoot 'tools\sync_codex_mcps.py'
    if ((Test-Path -LiteralPath $mcpsManifest -PathType Leaf) -and
        (Test-Path -LiteralPath $syncMcpsScript -PathType Leaf) -and
        (Test-Path -LiteralPath $codexConfigToml -PathType Leaf)) {
        Invoke-PythonScript -ScriptPath $syncMcpsScript -Arguments @('--manifest', $mcpsManifest, '--config', $codexConfigToml)
    }
}

$harnessDefaults = Join-Path $repoRoot 'harness-defaults.json'
$syncDefaultsScript = Join-Path $repoRoot 'tools\sync_harness_defaults.py'
if ((Test-Path -LiteralPath $harnessDefaults -PathType Leaf) -and
    (Test-Path -LiteralPath $syncDefaultsScript -PathType Leaf)) {
    $defaultArgs = @('--defaults', $harnessDefaults)
    if (Test-Path -LiteralPath $mcpsManifest -PathType Leaf) {
        $defaultArgs += @('--mcps', $mcpsManifest)
    }
    if (Test-Path -LiteralPath $claudeDir -PathType Container) {
        $defaultArgs += @('--claude-settings', (Join-Path $claudeDir 'settings.json'))
    }
    if (Test-Path -LiteralPath $piAgentDir -PathType Container) {
        $defaultArgs += @('--pi-settings', (Join-Path $piAgentDir 'settings.json'), '--pi-mcp', (Join-Path $piAgentDir 'mcp.json'))
    }
    if ((-not $SkipCodex) -and (Test-Path -LiteralPath $codexConfigToml -PathType Leaf)) {
        $defaultArgs += @('--codex-config', $codexConfigToml)
    }
    $t3Userdata = Join-Path $HOME '.t3\userdata'
    if (($ExportT3 -or $RestoreT3) -and (Test-Path -LiteralPath $t3Userdata -PathType Container)) {
        $defaultArgs += @('--t3-userdata', $t3Userdata)
        if ($ExportT3) { $defaultArgs += '--export-t3' }
        if ($RestoreT3) { $defaultArgs += '--restore-t3' }
    }
    Invoke-PythonScript -ScriptPath $syncDefaultsScript -Arguments $defaultArgs
}

$lintScript = Join-Path $repoRoot 'tools\lint_agent_sync.py'
if ((-not $SkipLint) -and (Test-Path -LiteralPath $lintScript -PathType Leaf)) {
    $lintArgs = @('--repo', $repoRoot, '--strict')
    if (Test-Path -LiteralPath (Join-Path $repoRoot '.git\hooks') -PathType Container) {
        $lintArgs += '--install-hook'
    }
    Invoke-PythonScript -ScriptPath $lintScript -Arguments $lintArgs
}

Write-Host ""
Write-Host "Verified links:"
Get-Item -LiteralPath $verifiedJunctions |
    Select-Object FullName, LinkType, Target |
    Format-Table -AutoSize

Write-Host "Composed instruction files:"
Get-Item -LiteralPath $writtenRuleFiles |
    Select-Object FullName, Length, LastWriteTime |
    Format-Table -AutoSize

Write-Host "Discovered skills:"
Get-ChildItem -LiteralPath (Join-Path $HOME '.agents\skills') -Directory |
    Select-Object -ExpandProperty Name |
    Sort-Object
