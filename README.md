```powershell
python -m pip install av pymediainfo pyexiftool jsonschema rfc3339-validator  
python main.py D:\videos -o metadata
```

- `main.py`: finds .avi/.mp4/.mov files and writes JSON files
  `D:\videos\sub\trial_1.mp4` -> `metadata\sub\trial_1.mp4.json`
- `read_1.py`: reads variables
- `read_2.py`: validates records against `$defs/HardwareandAcquisition` of `bestmeta_schema.json`

limits:
- `frame_rate`: MediaInfo reports 3 decimals (29.970 instead of 29.97003), which is about 1 frame per 9 h.
- `color_mode`: a monochrome camera recording into a YUV codec (e.g. H.264 yuv420p) reports `rgb`.
- `recording_start_datetime`: QuickTime `CreateDate` is UTC by specification. Some cameras store local time there, or the time the file was closed. AVI times without a zone are read as local time.
- `recording_end_datetime` is start + duration. Files have no end tag.
- `recording_software_*`: files written by FFmpeg report `Lavf`, which is the muxer, not the acquisition software.

Each JSON holds `file`, `hardware_and_acquisition`, `library_errors` and `schema_errors`.
Values a file doesn't contain are left out. `hardware.device_type` is always reported as missing, because it can't be read from a video.

## SLEAP `.slp` files

```bash
python main_slp.py /path/to/sleap_files -o metadata_slp --device-type camera
```

- `main_slp.py`: finds `.slp` files, writes `<name>.slp.json` and validates against `$defs/TrackingAnalysis` (needs `h5py`, `numpy`, `jsonschema`; no SLEAP install)
- `read_3.py`: reads the `.slp` HDF5 (provenance, skeleton, video, instance/point tables)
- `read_2.py`: `load_validator(schema, definition)` now takes the definition to validate against

Each JSON holds `file`, `tracking_analysis`, `source_info` (extra context, not validated), `library_errors` and `schema_errors`.

Filled from the file: `tracking_software_name/version`, `tracking_algorithm` (model type), `tracking_data_format`, `tracking_confidence_threshold` (`peak_threshold`), `tracking_software_settings`, `compute_hardware` (GPUs), `tracking_notes`, `n_bodyparts_tracked`, `n_individuals_tracked_per_arena` (max instances in a frame), `frames_without_tracked_individual/bodypart` (% of video frames), `tracking_manual_correction`.

limits:
- `device_type` (required) can't be read from an `.slp`; pass `--device-type`, otherwise it is reported as a schema error.
- `tracking_software_type` is always `standard`; the file can't tell whether SLEAP was modified.
- `tracking_manual_correction` is `true` only if user-labelled instances exist; `false` means none were found, not that the predictions were reviewed.
- `frames_without_tracked_bodypart` counts a frame as tracked if any keypoint is finite and visible. Percentages use the frame count from the video shape in the file.
- Not set: `preprocessing_steps`, `dropped_frames_*`, `behavioral_metrics`, `endpoint_definitions` (not in an `.slp`).
