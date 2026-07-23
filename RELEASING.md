# Pushing and Releasing Rippr

How to get code and builds from `C:\Program Files\Rippr` onto GitHub.

**The one rule:** every change ships as a **new** release. Never delete and re-upload
`Rippr.exe` on an existing tag — people who already downloaded that version would
have a different binary than the next person, with no way back to a known-good build.

---

## The Program Files problem

The working copy lives in `C:\Program Files\Rippr`, which is write-protected. Git
cannot unlink or overwrite files there, so `git pull`, `git merge`, and `git rebase`
all fail mid-operation with:

```
error: unable to unlink old 'README.md': Invalid argument
error: unable to create file LICENSE: Permission denied
```

Do not fight this with `--force`. Use a scratch clone instead.

### Scratch-clone workflow

Do all git work in a writable directory and copy files across:

```powershell
# 1. Clone somewhere writable (once per session)
git -C "$env:TEMP" clone https://github.com/TheHongMan/Rippr.git Rippr_work

# 2. Edit files in the clone, or copy the live ones in
Copy-Item "C:\Program Files\Rippr\app.py" "$env:TEMP\Rippr_work\app.py" -Force

# 3. Commit and push from the clone — no permission issues
cd "$env:TEMP\Rippr_work"
git add app.py
git commit -m "Describe the change"
git push
```

To push an edit back into the live app folder, elevation is required:

```powershell
Start-Process powershell -Verb RunAs -Wait -ArgumentList `
  "-NoProfile -Command `"Copy-Item '$env:TEMP\Rippr_work\app.py' 'C:\Program Files\Rippr\app.py' -Force`""
```

---

## Building the executable

PyInstaller must run elevated — it overwrites `dist\Rippr.exe` inside Program Files.

```powershell
Start-Process powershell -Verb RunAs -Wait -ArgumentList `
  "-NoProfile -Command `"Set-Location 'C:\Program Files\Rippr'; pyinstaller Rippr.spec --noconfirm`""
```

Before building, refresh the downloader — most site breakage is fixed upstream, and
whatever version is installed is the version baked into the `.exe`:

```powershell
python -m pip install --upgrade yt-dlp
```

`build/`, `dist/`, and `__pycache__/` are gitignored. The `.exe` is distributed
through Releases, not committed.

---

## Cutting a release

Pick the next version with semver:

| Change | Bump | Example |
| --- | --- | --- |
| Bug fix, dependency refresh | patch | `v1.1.0` → `v1.1.1` |
| New feature, new site support | minor | `v1.1.0` → `v1.2.0` |
| Breaking change to behaviour or settings | major | `v1.1.0` → `v2.0.0` |

Check what already exists so you never reuse a tag:

```powershell
$h = @{ Authorization = "token $env:GITHUB_TOKEN" }
Invoke-RestMethod "https://api.github.com/repos/TheHongMan/Rippr/releases" -Headers $h |
  Select-Object tag_name, published_at
```

Create the release:

```powershell
$h = @{ Authorization = "token $env:GITHUB_TOKEN"; "Content-Type" = "application/json" }
$body = @{
  tag_name = "v1.1.0"
  name     = "v1.1.0"
  body     = "- Fixed Instagram and X downloads by reading cookies from Firefox`n- Updated yt-dlp to 2026.7.4"
  draft    = $false
} | ConvertTo-Json
$release = Invoke-RestMethod -Method Post `
  -Uri "https://api.github.com/repos/TheHongMan/Rippr/releases" -Headers $h -Body $body
$release.html_url
```

Attach the build:

```powershell
$uh = @{ Authorization = "token $env:GITHUB_TOKEN"; "Content-Type" = "application/octet-stream" }
$bytes = [System.IO.File]::ReadAllBytes("C:\Program Files\Rippr\dist\Rippr.exe")
Invoke-RestMethod -Method Post `
  -Uri "https://uploads.github.com/repos/TheHongMan/Rippr/releases/$($release.id)/assets?name=Rippr.exe" `
  -Headers $uh -Body $bytes -TimeoutSec 400
```

The README's download link points at `/releases/latest`, so it follows the newest
release automatically — no edit needed per release.

---

## Tokens

Releases need a token with the `repo` scope, from
**GitHub → Settings → Developer settings → Personal access tokens (classic)**.

Keep it in an environment variable rather than pasting it into a command or a chat:

```powershell
$env:GITHUB_TOKEN = "ghp_..."          # current shell only
setx GITHUB_TOKEN "ghp_..."            # persist for future shells
```

A token that has been pasted anywhere shared should be treated as compromised —
revoke it on that same settings page and issue a new one.

---

## Checklist

1. `pip install --upgrade yt-dlp`
2. Edit and test `app.py`
3. Rebuild the `.exe` (elevated)
4. Sanity-check the app launches and a download completes
5. Commit and push from the scratch clone
6. Create a **new** tag and release
7. Upload `Rippr.exe` to that new release
