# DeltaFuse v2 product installer for PowerShell
[CmdletBinding()]
param(
    [string]$TargetDir = ".",
    [switch]$Force,
    [ValidateSet("prompt", "bridge", "preserve", "replace")]
    [string]$AgentsMd = "preserve"
)

$ErrorActionPreference = "Stop"
$FrameworkRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
# FW-5: against PowerShell's location, not the process directory. [IO.Path]::GetFullPath reads the
# process directory, which Set-Location does not move: `cd product; init.ps1` installed into the
# directory the shell was started in (2026-11-16: into the framework checkout itself).
$TargetRoot = [System.IO.Path]::GetFullPath(
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TargetDir))
$FrameworkVersion = (Get-Content -LiteralPath (Join-Path $FrameworkRoot "VERSION") -Raw).Trim()
$SchemaVersion = 3

# Must stay in sync with normalize_line_endings in src/deltafuse/core/hasher.py: a file with
# no NUL byte is text and hashes with CRLF read as LF, so a CRLF and an LF checkout pin alike
function Get-IdentityFileHash {
    param([string]$Path)
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    if ([System.Array]::IndexOf($bytes, [byte]13) -ge 0 -and [System.Array]::IndexOf($bytes, [byte]0) -lt 0) {
        # Latin-1 maps every byte to one char and back, so only CRLF pairs change
        $latin1 = [System.Text.Encoding]::GetEncoding(28591)
        $bytes = $latin1.GetBytes($latin1.GetString($bytes).Replace("`r`n", "`n"))
    }
    $hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString($hasher.ComputeHash($bytes))).Replace("-", "").ToLowerInvariant()
    }
    finally {
        $hasher.Dispose()
    }
}

function Get-FrameworkContentHash {
    $roots = @("docs", "process", "scripts", "tests", "src")
    $records = foreach ($root in $roots) {
        $absolute = Join-Path $FrameworkRoot $root
        if (Test-Path -LiteralPath $absolute) {
            # -Force: hasher.py hashes Hidden and System files too (Thumbs.db, desktop.ini)
            Get-ChildItem -LiteralPath $absolute -Recurse -File -Force | ForEach-Object {
                # Must stay in sync with src/deltafuse/core/hasher.py: skip transient caches and pip's build metadata
                if ($_.FullName.Substring($FrameworkRoot.Length) -match '(__pycache__|\.pytest_cache|[^\\/]+\.egg-info)[\\/]') { return }
                $relative = $_.FullName.Substring($FrameworkRoot.Length).TrimStart('\', '/').Replace('\', '/').ToLowerInvariant()
                $fileHash = Get-IdentityFileHash $_.FullName
                "$relative`:$fileHash"
            }
        }
    }
    $versionPath = Join-Path $FrameworkRoot "VERSION"
    $versionHash = Get-IdentityFileHash $versionPath
    $records += "version:$versionHash"
    # DF3-003 / SEC-02: entrypoints (pyproject.toml scripts table) are pinned too
    $pyprojectPath = Join-Path $FrameworkRoot "pyproject.toml"
    $pyprojectHash = Get-IdentityFileHash $pyprojectPath
    $records += "pyproject:$pyprojectHash"

    $orderedRecords = [string[]]$records
    [System.Array]::Sort($orderedRecords, [System.StringComparer]::Ordinal)
    $payload = ($orderedRecords -join "`n") + "`n"
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
    $hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString($hasher.ComputeHash($bytes))).Replace("-", "").ToLowerInvariant()
    }
    finally {
        $hasher.Dispose()
    }
}

function Copy-TemplateFile {
    param([string]$SourceRelative, [string]$TargetRelative)

    $source = Join-Path $FrameworkRoot $SourceRelative
    $target = Join-Path $TargetRoot $TargetRelative
    $parent = Split-Path -Parent $target
    New-Item -ItemType Directory -Path $parent -Force | Out-Null

    if (Test-Path -LiteralPath $target) {
        Write-Host "Preserving existing $TargetRelative" -ForegroundColor DarkYellow
        return
    }

    $content = [IO.File]::ReadAllText($source)
    $versionMarker = "0.0.0 # deltafuse:version-template"
    if ($content.Contains($versionMarker)) {
        [IO.File]::WriteAllText($target, $content.Replace($versionMarker, $FrameworkVersion), (New-Object Text.UTF8Encoding $false))
    } else {
        Copy-Item -LiteralPath $source -Destination $target -Force
    }
}

function Resolve-VersionMarkers {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $content = [IO.File]::ReadAllText($Path)
    $marker = "0.0.0 # deltafuse:version-template"
    if ($content.Contains($marker)) {
        [IO.File]::WriteAllText($Path, $content.Replace($marker, $FrameworkVersion), (New-Object Text.UTF8Encoding $false))
    }
}

function Sync-HostInstructions {
    $override = Join-Path $TargetRoot "AGENTS.override.md"
    $agents = Join-Path $TargetRoot "AGENTS.md"
    $effective = if (Test-Path -LiteralPath $override) { $override } elseif (Test-Path -LiteralPath $agents) { $agents } else { $null }
    $mode = $AgentsMd
    if ($mode -eq "prompt") {
        if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { throw "-AgentsMd prompt requires an interactive TTY." }
        $choice = Read-Host "Effective $(if ($effective) { Split-Path -Leaf $effective } else { 'AGENTS.md (new)' }): [b]ridge, [p]reserve, [r]eplace"
        $mode = @{ b = "bridge"; p = "preserve"; r = "replace" }[$choice.ToLowerInvariant()]
        if (-not $mode) { throw "No valid AGENTS.md integration choice was made." }
    }
    if ($mode -eq "preserve") { return $mode }
    if ($mode -eq "bridge") {
        $target = if ($effective) { $effective } else { $agents }
        $text = if (Test-Path -LiteralPath $target) { [IO.File]::ReadAllText($target) } else { "" }
        $begin = ([regex]::Matches($text, '<!-- deltafuse:bridge -->')).Count; $end = ([regex]::Matches($text, '<!-- /deltafuse:bridge -->')).Count
        if ($begin -ne $end -or $begin -gt 1) { throw "Damaged or ambiguous DeltaFuse bridge markers in $target" }
        if ($begin -eq 0) { [IO.File]::WriteAllText($target, $text + $(if ($text) { "`n" } else { "" }) + "<!-- deltafuse:bridge -->`n## DeltaFuse`n`nWhen work is explicitly run through DeltaFuse, load the installed DeltaFuse ``run`` skill and follow ``deltafuse next --json``. DeltaFuse governs lifecycle artifacts; repository rules continue to govern code, tests, security, and style.`n<!-- /deltafuse:bridge -->`n", (New-Object Text.UTF8Encoding $false)) }
        return $mode
    }
    if (-not $effective) { throw "-AgentsMd replace requires an existing effective host instruction file." }
    if (-not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected -and (Read-Host "Replace $effective completely? Type replace") -ne "replace") { throw "AGENTS.md replacement cancelled." }
    $temporary = Join-Path (Split-Path -Parent $effective) ("." + (Split-Path -Leaf $effective) + ".deltafuse.tmp")
    try {
        Copy-Item -LiteralPath (Join-Path $FrameworkRoot "process/templates/AGENTS.md") -Destination $temporary -Force
        [IO.File]::Replace($temporary, $effective, $null)
    } finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
    }
    return $mode
}

# Where git runs this repository's hooks from, as src/deltafuse/core/leash.py finds it: honours
# core.hooksPath and a `.git` file (submodule, worktree). $null when there is no git or the
# directory lies outside the repository and its git directory (shared with other repositories).
function Get-LeashHooksDir {
    param([switch]$Quiet)
    if (-not (Test-Path -LiteralPath (Join-Path $TargetRoot ".git"))) {
        return $null
    }
    Push-Location -LiteralPath $TargetRoot
    try {
        $answer = @(& git rev-parse --git-path hooks --git-common-dir 2>$null)
        if ($LASTEXITCODE -ne 0 -or $answer.Count -ne 2) { return $null }
    }
    finally {
        Pop-Location
    }
    $full = foreach ($p in $answer) {
        if ([System.IO.Path]::IsPathRooted($p)) { [System.IO.Path]::GetFullPath($p) }
        else { [System.IO.Path]::GetFullPath((Join-Path $TargetRoot $p)) }
    }
    $hooks = $full[0].TrimEnd('\', '/')
    foreach ($ownDir in @([System.IO.Path]::GetFullPath($TargetRoot).TrimEnd('\', '/'), $full[1].TrimEnd('\', '/'))) {
        if ($hooks.Equals($ownDir, [System.StringComparison]::OrdinalIgnoreCase) -or
            $hooks.StartsWith($ownDir + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $hooks
        }
    }
    if (-not $Quiet) {
        [Console]::Error.WriteLine("deltafuse: core.hooksPath points at $hooks, outside this repository; the leash pre-commit and pre-merge-commit hooks were not put there. Run .deltafuse/hooks/pre-commit from the pre-commit and pre-merge-commit hooks in that directory to have commits and merges judged.")
    }
    return $null
}

function Sync-LeashHook {
    param([string]$Mode)
    $marker = "Generated by DeltaFuse installer. DO NOT EDIT."
    $script = (@(
        "#!/bin/sh",
        "# Generated by DeltaFuse installer. DO NOT EDIT.",
        "root=`$(git rev-parse --show-toplevel) || exit 1",
        "cd `"`$root`" || exit 1",
        "# No DeltaFuse on this branch: the pin is in neither the working tree, the index nor HEAD.",
        "[ -f .deltafuse/lock.yaml ] || git cat-file -e :.deltafuse/lock.yaml 2>/dev/null || git cat-file -e HEAD:.deltafuse/lock.yaml 2>/dev/null || exit 0",
        "# The interpreter that ran the installer; DELTAFUSE_PYTHON overrides it, and ``python`` on PATH",
        "# runs only when that one is gone. Running init again on another machine rewrites this line.",
        "installed=@DELTAFUSE_PYTHON@",
        "py=`"`${DELTAFUSE_PYTHON:-`$installed}`"",
        "[ -n `"`$DELTAFUSE_PYTHON`" ] || [ -f `"`$py`" ] || py=python",
        "# Judge the index, which is what this commit records (df-leash #1).",
        "DELTAFUSE_LEASH_INDEX=1",
        "export DELTAFUSE_LEASH_INDEX",
        "exec `"`$py`" -m deltafuse leash `"`$root`""
    ) -join "`n") + "`n"
    # B-9: the interpreter this install found - DELTAFUSE_PYTHON, else python3 or python on PATH -
    # as a POSIX path, single-quoted for sh, in place of @DELTAFUSE_PYTHON@.
    $hookPython = $env:DELTAFUSE_PYTHON
    if (-not $hookPython) {
        $found = Get-Command python3, python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        $hookPython = if ($found) { $found.Source } else { "python" }
    }
    $hookPython = $hookPython.Replace('\', '/')
    $script = $script.Replace("@DELTAFUSE_PYTHON@", "'" + $hookPython.Replace("'", "'\''") + "'")
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $managed = Join-Path $TargetRoot ".deltafuse/hooks/pre-commit"
    $hooksDir = Get-LeashHooksDir -Quiet:($Mode -eq "off")
    # The same script as pre-merge-commit: a clean `git merge` runs no pre-commit (3.4.1 D2).
    $hookNames = @("pre-commit", "pre-merge-commit")
    $gitHooks = if ($hooksDir) { @($hookNames | ForEach-Object { Join-Path $hooksDir $_ }) } else { @() }
    if ($Mode -eq "off") {
        foreach ($path in @($managed) + $gitHooks) {
            if ($path -and (Test-Path -LiteralPath $path)) {
                $text = [System.IO.File]::ReadAllText($path)
                if ($text.Contains($marker)) {
                    Remove-Item -LiteralPath $path -Force
                }
            }
        }
        return
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $managed) -Force | Out-Null
    [System.IO.File]::WriteAllText($managed, $script, $utf8)
    foreach ($gitHook in $gitHooks) {
        $name = Split-Path -Leaf $gitHook
        $judged = if ($name -eq "pre-commit") { "commits" } else { "merges" }
        if (Test-Path -LiteralPath $gitHook) {
            $existing = [System.IO.File]::ReadAllText($gitHook)
            if (-not $existing.Contains($marker)) {
                [Console]::Error.WriteLine("deltafuse: $gitHook is a $name hook DeltaFuse did not write and is left as it is; run .deltafuse/hooks/pre-commit from it to have $judged judged by the leash.")
                continue
            }
        }
        New-Item -ItemType Directory -Path (Split-Path -Parent $gitHook) -Force | Out-Null
        [System.IO.File]::WriteAllText($gitHook, $script, $utf8)
    }
}

function Get-NestedFrameworkRel {
    $fw = [System.IO.Path]::GetFullPath($FrameworkRoot).TrimEnd('\', '/')
    $tgt = [System.IO.Path]::GetFullPath($TargetRoot).TrimEnd('\', '/')
    if ([string]::Equals($fw, $tgt, [System.StringComparison]::OrdinalIgnoreCase)) {
        return "."
    }
    $prefix = $tgt + [System.IO.Path]::DirectorySeparatorChar
    if ($fw.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $fw.Substring($prefix.Length).Replace('\', '/')
    }
    return $null
}

function Get-RelativePath {
    param([string]$FromDir, [string]$ToPath)
    $fromFull = [System.IO.Path]::GetFullPath($FromDir).TrimEnd('\') + '\'
    $toFull = [System.IO.Path]::GetFullPath($ToPath)
    $fromUri = New-Object System.Uri $fromFull
    $toUri = New-Object System.Uri $toFull
    return [System.Uri]::UnescapeDataString($fromUri.MakeRelativeUri($toUri).ToString()).Replace('/', [System.IO.Path]::DirectorySeparatorChar)
}

function Test-ReparsePoint {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        return $false
    }
    $item = Get-Item -LiteralPath $Path -Force
    return [bool]$item.LinkType
}

function Remove-SkillSlot {
    param([string]$Destination)
    if (-not (Test-Path -LiteralPath $Destination)) {
        return
    }
    if (Test-ReparsePoint $Destination) {
        Remove-Item -LiteralPath $Destination -Force
        return
    }
    Remove-Item -LiteralPath $Destination -Recurse -Force
}

function Test-GeneratedSkillSlot {
    param([string]$Destination)
    if (Test-ReparsePoint $Destination) { return $true }
    return Test-Path -LiteralPath (Join-Path $Destination ".deltafuse-generated.yaml")
}

function New-DirLink {
    param([string]$LinkPath, [string]$TargetPath)
    $rel = Get-RelativePath (Split-Path -Parent $LinkPath) $TargetPath
    try {
        New-Item -ItemType SymbolicLink -Path $LinkPath -Target $rel -ErrorAction Stop | Out-Null
        return $true
    } catch {
        try {
            New-Item -ItemType Junction -Path $LinkPath -Target ([System.IO.Path]::GetFullPath($TargetPath)) -ErrorAction Stop | Out-Null
            return $true
        } catch {
            return $false
        }
    }
}

function Install-SkillCopy {
    param([string]$Source, [string]$Destination, [string]$SkillName, [string]$ContentHash)
    Copy-Item -LiteralPath $Source -Destination $Destination -Recurse -Force
    $skillFile = Join-Path $Destination "SKILL.md"
    $skillContent = Get-Content -LiteralPath $skillFile -Raw
    $banner = "---`n# DO NOT EDIT: generated by DeltaFuse installer.`n# deltafuse-version: $FrameworkVersion`n# deltafuse-source: deltafuse://v$FrameworkVersion/skills/$skillName`n# deltafuse-content-hash: sha256:$ContentHash`n"
    $skillContent = [regex]::Replace($skillContent, '\A---\r?\n', $banner)
    Set-Content -LiteralPath $skillFile -Value $skillContent -Encoding utf8 -NoNewline
    @"
generated_by: deltafuse@$FrameworkVersion
source: deltafuse://v$FrameworkVersion/skills/$SkillName
content_hash: sha256:$ContentHash
"@ | Set-Content -LiteralPath (Join-Path $Destination ".deltafuse-generated.yaml") -Encoding utf8 -NoNewline
}

function Install-GeneratedSkills {
    param([string]$AdapterRootRelative, [string]$ContentHash, [string]$Mode, [string]$NestedRel)

    $adapterRoot = Join-Path $TargetRoot $AdapterRootRelative
    New-Item -ItemType Directory -Path $adapterRoot -Force | Out-Null
    $actualMode = $Mode
    $skillDirectories = @(Get-ChildItem -LiteralPath (Join-Path $FrameworkRoot "process/skills") -Directory)

    if ($Mode -eq "link") {
        $probe = Join-Path $adapterRoot ".deltafuse-link-probe"
        if (-not (New-DirLink $probe $skillDirectories[0].FullName)) {
            $actualMode = "copy"
        }
        if (Test-Path -LiteralPath $probe) {
            Remove-SkillSlot $probe
        }
    }

    foreach ($skillDirectory in $skillDirectories) {
        $skillName = $skillDirectory.Name
        $destination = Join-Path $adapterRoot $skillName
        if (Test-Path -LiteralPath $destination) {
            if (-not (Test-GeneratedSkillSlot $destination)) {
                Write-Warning "Preserving non-generated skill: $AdapterRootRelative/$skillName"
                continue
            }
            Remove-SkillSlot $destination
        }
        if ($actualMode -eq "link") {
            if (-not (New-DirLink $destination $skillDirectory.FullName)) {
                $actualMode = "copy"
                Install-SkillCopy $skillDirectory.FullName $destination $skillName $ContentHash
            }
        } else {
            Install-SkillCopy $skillDirectory.FullName $destination $skillName $ContentHash
        }
    }

    $adapterMarker = Join-Path $adapterRoot ".deltafuse-generated.yaml"
    if ($actualMode -eq "link" -and $NestedRel) {
        @"
generated_by: deltafuse@$FrameworkVersion
mode: link
source: $NestedRel
content_hash: sha256:$ContentHash
"@ | Set-Content -LiteralPath $adapterMarker -Encoding utf8 -NoNewline
    } elseif (Test-Path -LiteralPath $adapterMarker) {
        $markerText = Get-Content -LiteralPath $adapterMarker -Raw
        if ($markerText -match 'mode:\s*link') {
            Remove-Item -LiteralPath $adapterMarker -Force
        }
    }
    return $actualMode
}

# FW-2 (owner's decision R4), as src/deltafuse/core/leash.py repository_layout_error: a product
# below the root of a git repository is refused before anything is written - the hook and the
# leash read paths from the repository root, so nothing there would be judged.
$probe = $TargetRoot
while ($probe -and -not (Test-Path -LiteralPath $probe -PathType Container)) { $probe = Split-Path -Parent $probe }
if ($probe -and (Get-Command git -ErrorAction SilentlyContinue)) {
    $prefix = $null
    $inRepository = $false
    Push-Location -LiteralPath $probe
    try {
        $previousPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $prefix = (& git rev-parse --show-prefix 2>$null | Out-String).Trim()
        $inRepository = ($LASTEXITCODE -eq 0)
        $top = if ($inRepository) { (& git rev-parse --show-toplevel 2>$null | Out-String).Trim() } else { "" }
        $ErrorActionPreference = $previousPreference
    }
    finally {
        Pop-Location
        $global:LASTEXITCODE = 0  # git's "not a repository" is an answer here, not this script's exit code
    }
    if ($inRepository -and ($prefix -or ($probe -ne $TargetRoot))) {
        throw "$TargetRoot is a subdirectory of the git repository at $top. DeltaFuse supports a product only at the root of its repository (or with no git): the pre-commit hook and the leash read paths from the repository root, so nothing in a subdirectory would be judged. Give the product its own repository (a submodule works); a monorepo layout is a roadmap item."
    }
}

Write-Host "Installing DeltaFuse $FrameworkVersion into $TargetRoot..." -ForegroundColor Cyan
New-Item -ItemType Directory -Path $TargetRoot -Force | Out-Null

# Append DeltaFuse-generated artifacts to host project .gitignore
$gitignorePath = Join-Path $TargetRoot ".gitignore"
$gitignoreEntries = @(
    ".deltafuse/hooks/",
    ".deltafuse/tmp/",
    ".agents/skills/",
    ".cursor/skills/",
    ".gemini/skills/"
)
$gitignoreContent = ""
if (Test-Path -LiteralPath $gitignorePath) {
    $gitignoreContent = Get-Content -LiteralPath $gitignorePath -Raw
}
if ($null -eq $gitignoreContent) { $gitignoreContent = "" }
# FW-19: each entry on a line of its own, after the last line of what is there (the entries were
# glued onto it, and `-not $x -match` tested the wrong thing); no BOM, which would make the
# first line match nothing.
$newEntries = @($gitignoreEntries | Where-Object { -not $gitignoreContent.Contains($_) })
if ($newEntries.Count -gt 0) {
    $kept = $gitignoreContent.TrimEnd()
    if ($kept) { $kept += "`n" }
    $updatedContent = $kept + ($newEntries -join "`n") + "`n"
    [System.IO.File]::WriteAllText($gitignorePath, $updatedContent, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Updated host .gitignore with DeltaFuse entries" -ForegroundColor DarkYellow
}

$FrameworkHash = Get-FrameworkContentHash
$configPath = Join-Path $TargetRoot ".deltafuse/config.yaml"
$configExisted = Test-Path -LiteralPath $configPath
$lockPath = Join-Path $TargetRoot ".deltafuse/lock.yaml"
if ((Test-Path -LiteralPath $lockPath) -and -not $Force) {
    $existingLock = Get-Content -LiteralPath $lockPath -Raw
    if ($existingLock -notmatch [regex]::Escape("content_hash: sha256:$FrameworkHash")) {
        throw "A different DeltaFuse lock already exists. Rerun with -Force for an explicit upgrade."
    }
}

$directories = @(
    ".deltafuse",
    "docs/intake",
    "docs/changes",
    "docs/spec",
    "docs/decisions",
    "docs/archive/intake",
    "docs/archive/changes"
)
foreach ($directory in $directories) {
    New-Item -ItemType Directory -Path (Join-Path $TargetRoot $directory) -Force | Out-Null
}

$agentsMdMode = Sync-HostInstructions
Copy-TemplateFile "process/templates/.deltafuse/config.yaml" ".deltafuse/config.yaml"
Resolve-VersionMarkers (Join-Path $TargetRoot ".deltafuse/config.yaml")
Copy-TemplateFile "process/templates/docs/intake/README.md" "docs/intake/README.md"
Copy-TemplateFile "process/templates/docs/changes/README.md" "docs/changes/README.md"
Copy-TemplateFile "process/templates/docs/spec/README.md" "docs/spec/README.md"
Copy-TemplateFile "process/templates/docs/spec/context.md" "docs/spec/context.md"
Copy-TemplateFile "process/templates/docs/spec/_capabilities.yaml" "docs/spec/_capabilities.yaml"
Copy-TemplateFile "process/templates/docs/decisions/README.md" "docs/decisions/README.md"
Copy-TemplateFile "process/templates/docs/decisions/DEC-0000-template.md" "docs/decisions/DEC-0000-template.md"
Copy-TemplateFile "process/templates/docs/archive/README.md" "docs/archive/README.md"
Copy-TemplateFile "process/templates/docs/archive/intake/README.md" "docs/archive/intake/README.md"
Copy-TemplateFile "process/templates/docs/archive/changes/README.md" "docs/archive/changes/README.md"
Copy-TemplateFile "process/templates/CHANGELOG.md" "CHANGELOG.md"
Copy-TemplateFile "process/templates/.github/workflows/deltafuse-leash.yml" ".github/workflows/deltafuse-leash.yml"

$configSource = $null
$adapterModeRequested = "auto"
if (Test-Path -LiteralPath $configPath) {
    $configRaw = Get-Content -LiteralPath $configPath -Raw
    $sourceMatch = [regex]::Match($configRaw, "(?m)^\s{2}source:\s*(\S+)\s*$")
    if ($sourceMatch.Success) {
        $configSource = $sourceMatch.Groups[1].Value
    }
    $modeMatch = [regex]::Match($configRaw, "(?m)^\s{2}mode:\s*(\S+)\s*$")
    if ($modeMatch.Success) {
        $adapterModeRequested = $modeMatch.Groups[1].Value.Trim().ToLowerInvariant()
    }
}
if ($adapterModeRequested -notin @("auto", "link", "copy")) {
    throw "Invalid .deltafuse/config.yaml adapters.mode: $adapterModeRequested"
}

$nestedRel = Get-NestedFrameworkRel
$adapterMode = if ($adapterModeRequested -eq "copy") {
    "copy"
} elseif ($adapterModeRequested -eq "link") {
    if (-not $nestedRel) {
        throw "adapters.mode is link but the framework checkout is not inside the product (use a git submodule or vendor path, or set adapters.mode to copy)."
    }
    "link"
} elseif ($nestedRel) {
    "link"
} else {
    "copy"
}

$effectiveSource = if ($adapterMode -eq "link" -and $nestedRel) {
    $nestedRel
} elseif ($configSource -and $configSource -ne "deltafuse" -and -not $configSource.StartsWith("deltafuse://")) {
    $configSource
} else {
    "deltafuse://v$FrameworkVersion"
}

if (Test-Path -LiteralPath $configPath) {
    $configContent = Get-Content -LiteralPath $configPath -Raw
    $dirty = $false
    if (-not $configExisted -or $Force) {
        if ($configContent -notmatch "(?m)^\s{2}version:\s*\S+\s*$") {
            throw "Cannot update framework version: .deltafuse/config.yaml has no indented version field."
        }
        $configContent = [regex]::Replace($configContent, "(?m)^(\s{2}version:\s*)\S+(\s*)$", "`${1}$FrameworkVersion`${2}", 1)
        $dirty = $true
    }
    if ($adapterMode -eq "link" -or (-not $configExisted -or $Force)) {
        $configContent = [regex]::Replace($configContent, "(?m)^(\s{2}source:\s*)\S+(\s*)$", "`${1}$effectiveSource`${2}", 1)
        $dirty = $true
    }
    if ($dirty) {
        Set-Content -LiteralPath $configPath -Value $configContent -Encoding utf8 -NoNewline
    }
}

$leashMode = "enforce"  # a missing key is enforce for every reader (FW-6)
if (Test-Path -LiteralPath $configPath) {
    $cfgText = Get-Content -LiteralPath $configPath -Raw
    if ($cfgText -match '(?m)^\s+leash:\s+(\S+)\s*$') {
        $extractedLeash = $Matches[1].Trim().Trim('"').Trim("'")
        if ($extractedLeash -notin @("off", "advisory", "enforce")) {
            throw "Invalid .deltafuse/config.yaml workflow.leash: $extractedLeash"
        }
        $leashMode = $extractedLeash
    }
}

@"
schema_version: $SchemaVersion
framework:
  version: $FrameworkVersion
  source: $effectiveSource
  content_hash: sha256:$FrameworkHash
"@ | Set-Content -LiteralPath $lockPath -Encoding utf8 -NoNewline

$adapterRoots = @()
if (Test-Path -LiteralPath $configPath) {
    $configLines = Get-Content -LiteralPath $configPath
    $inAdapters = $false
    $inRoots = $false
    foreach ($line in $configLines) {
        if ($line -match "^adapters:\s*$") { $inAdapters = $true; continue }
        if ($inAdapters -and $line -match "^\s+roots:\s*$") { $inRoots = $true; continue }
        if ($inRoots) {
            if ($line -match "^\s+-\s*(.+)\s*$") {
                $adapterRoots += $Matches[1].Trim()
            } elseif ($line -match "^\S" -or ($line -match "^\s+\S" -and $line -notmatch "^\s+roots:")) {
                $inAdapters = $false
                $inRoots = $false
            }
        }
    }
}
if ($adapterRoots.Count -eq 0) {
    $adapterRoots = @(".agents/skills", ".cursor/skills", ".gemini/skills")
}

foreach ($root in $adapterRoots) {
    $used = Install-GeneratedSkills $root $FrameworkHash $adapterMode $nestedRel
    if ($used -ne "link") {
        $adapterMode = "copy"
    }
}

if ($adapterModeRequested -eq "link" -and $adapterMode -ne "link") {
    throw "Could not create skill symlinks. On Windows enable Developer Mode, or set adapters.mode to copy."
}

if ($adapterMode -eq "copy" -and $nestedRel -and $effectiveSource -eq $nestedRel) {
    $effectiveSource = "deltafuse://v$FrameworkVersion"
    if (Test-Path -LiteralPath $configPath) {
        $configContent = Get-Content -LiteralPath $configPath -Raw
        $configContent = [regex]::Replace($configContent, "(?m)^(\s{2}source:\s*)\S+(\s*)$", "`${1}$effectiveSource`${2}", 1)
        Set-Content -LiteralPath $configPath -Value $configContent -Encoding utf8 -NoNewline
    }
    @"
schema_version: $SchemaVersion
framework:
  version: $FrameworkVersion
  source: $effectiveSource
  content_hash: sha256:$FrameworkHash
"@ | Set-Content -LiteralPath $lockPath -Encoding utf8 -NoNewline
}

Sync-LeashHook $leashMode

Write-Host "DeltaFuse installed. Canonical process remains external; product state is under docs/." -ForegroundColor Green
Write-Host "agents_md_mode: $agentsMdMode" -ForegroundColor Green
if ($adapterMode -eq "link") {
    Write-Host "Adapter skills are relative links into the nested framework checkout." -ForegroundColor Green
}
