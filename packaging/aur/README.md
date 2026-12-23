# AUR package

`PKGBUILD` builds LSMM from the tagged GitHub archive. It is not on the AUR
yet; that happens with the 1.0 release. CI (job "Arch package") builds and
installs it in a clean Arch container from the current checkout.

The package writes `lsmm/_packaged.py`, which turns LSMM's self-update off and
makes *Settings › App Updates* and `lsmm self-update` name the package manager.
Other distribution packages should ship the same file:

```python
PACKAGE_MANAGER = "dnf"
UPDATE_COMMAND = "sudo dnf upgrade lsmm"
```

## Publishing a release

1. Tag the release on GitHub (the version in `pyproject.toml` and `pkgver` must match).
2. In a clone of `ssh://aur@aur.archlinux.org/lsmm.git`, copy `PKGBUILD` and run:

   ```bash
   updpkgsums                        # replaces SKIP with the real checksum
   makepkg --printsrcinfo > .SRCINFO
   makepkg -si                       # build and install once
   git add PKGBUILD .SRCINFO && git commit -m "lsmm <version>" && git push
   ```
