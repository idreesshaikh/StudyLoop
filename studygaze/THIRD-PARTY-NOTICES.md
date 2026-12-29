# Acknowledgements

StudyGaze is MIT-licensed. It is built with the work below, each under its own licence.

## In the app

| | Licence |
| --- | --- |
| Electron | MIT (`electron.txt`; Chromium and its parts in `chromium.html`) |
| React, React DOM, Scheduler, ws, js-yaml | MIT |
| Lucide icons | ISC |
| argparse (JavaScript) | Python-2.0 |
| Python 3.10, built by python-build-standalone | PSF-2.0 |
| FFmpeg 9.0, with x264 and x265 | GPL-2.0-or-later |
| h5py, imageio-ffmpeg, NumPy, pandas | BSD |
| OpenCV, tzdata | Apache-2.0 |
| pip, PyObjC (Mac), jeepney (Linux), pytz, setuptools, six, tomli | MIT |
| python-xlib (Linux) | LGPL-2.1-or-later |
| python-dateutil | Apache-2.0 or BSD-3-Clause |

The full licence of each Python package is beside it, in the app under `Contents/Resources/recorder/python/lib/python3.10`.
FFmpeg runs as a program of its own; its source is at https://ffmpeg.org/download.html, and the build comes from
https://github.com/imageio/imageio-binaries.

## Added with eye tracking

These are not part of StudyGaze. **Settings > Eye tracking > Add** downloads them from the Python Package Index to this Mac, each
under its own licence.

- Tobii Pro SDK (`tobii-research`), under Tobii's licence for research use. Eye tracking by Tobii.
- Titta and TittaPy, by Diederick Niehorster, Marcus Nyström and others. Cite Niehorster, Andersson and Nyström (2020),
  https://doi.org/10.3758/s13428-020-01358-8, in work that uses them.
- I2MC, by Roy Hessels, Diederick Niehorster and others (MIT). Cite Hessels et al. (2017),
  https://doi.org/10.3758/s13428-016-0822-1.
- PsychoPy (GPL-3.0-or-later), with PyQt6 (GPL-3.0).
- What these four need, listed in `recorder/eye-tracking.txt`.
