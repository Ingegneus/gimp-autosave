# Changelog

## [Unreleased]

### Added
- Background service started automatically with GIMP that backs up images
  with unsaved changes as XCF recovery files.
- Rotation of backups per image and cleanup of old crash leftovers.
- Startup notice when a previous session left recoverable images.
- *File ▸ Recover Autosaved Images…* dialog to open or delete backups.
- *Edit ▸ Autosave Settings…* dialog (also scriptable non-interactively),
  showing where backups and the log are.
- Recovered images are opened from a copy next to the original, so saving
  them never writes into the backups folder.
- Images unchanged since their last backup are skipped (forced every 6th time).
- Images are saved directly instead of via a duplicate when a startup check
  shows that is safe.
- Leftovers in previously used backup folders are still offered and pruned.
- Closing an image with *Discard Changes* keeps its backups; they are listed
  in the Recover dialog right away (marked “closed without saving”).
