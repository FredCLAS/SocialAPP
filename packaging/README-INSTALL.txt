SocialOps (local install, not yet signed by Apple)

1. Drag the SocialOps disk image's "install.command" to Terminal, or double-click it.
   If macOS says it can't be opened because it is from an unidentified developer:
   right-click install.command, choose Open, then Open again.
   If the disk image itself was downloaded from the internet, run once in Terminal:
     xattr -dr com.apple.quarantine /Volumes/SocialOps

2. The installer needs Python 3.12 or newer. If it is missing:
     brew install python@3.12

3. It creates:
   ~/Library/Application Support/SocialOps/   config, database, assets, reports
   ~/Library/Application Support/SocialOps/venv   the app's Python environment
   ~/.local/bin/socialops   command line entry point

4. Then run:
     socialops doctor
   and fill in every value it reports as a placeholder in
   ~/Library/Application Support/SocialOps/brands.toml

5. Connect accounts on this Mac (see README.md in the source folder):
   socialops auth canva, socialops --live insights-pull, and so on.

To remove: delete ~/Library/Application Support/SocialOps and ~/.local/bin/socialops.
Your data is in those folders; deleting them deletes it.
