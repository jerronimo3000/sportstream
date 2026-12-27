# Roadmap

## Remove commercials from recordings

After TVHeadend or Jellyfin records something, automatically run the
recorded file through a commercial-detection tool so the stored file
plays back without commercials.

Open questions to settle when this work starts:

- Detection: Comskip is the established tool for this; evaluate it (or a
  maintained fork) against sports recordings, which may need tuning.
- Cutting: lossless ffmpeg segment-cut from the detection output, or a
  full re-mux; the result must stay seekable.
- Trigger: hook into TVHeadend's post-recording pipe / script support
  and/or a Jellyfin post-recording plugin or post-processing script, so
  it works whichever recorder made the file.