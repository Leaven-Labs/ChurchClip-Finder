"""Entry point of ChurchClips Finder.app (PyInstaller runs this file)."""

import multiprocessing

if __name__ == "__main__":
    # Libraries start helper processes (multiprocessing's resource tracker) by running
    # this same executable. Without this call, each helper would open a whole new copy
    # of the app with its own window. It must come before anything else.
    multiprocessing.freeze_support()

    from churchclips.desktop import main

    main()
