# rim-presorting

Semi-automated morphological pre-sorting of fragmentary ceramic profiles: outline extraction, turning functions, Dynamic Time Warping and density-based clustering.

The tool takes a folder of scanned or vector-derived profile drawings and returns a set of candidate morphological groups, together with diagnostic plots and a printable catalogue. It is intended as a preliminary sorting step: the groups it produces are a point of departure for the ceramic specialist, not a finished typology.

Developed for the study of briquetage rim sherds from the salt-production site of Piscina Torta (Ostia, Italy), but applicable to any assemblage documented through conventional profile drawings.

## What it does

The procedure runs in four stages, each exposed through a graphical interface.

1. **Outline extraction.** Each drawing is binarised and the outermost closed contour of the profile is extracted and smoothed. Internal hatching and section conventions are discarded.
2. **Wall inclination.** A straight line is fitted to the lower portion of the profile and its angle to the vertical is recorded. Profiles are then sorted into three inclination bands — closed, cylindrical and open — using a symmetric angular threshold.
3. **Shape representation and clustering.** A fixed band beneath the lip is retained from each profile and described by its turning function, which records the tangent angle along the normalised arc length. Pairwise dissimilarities are computed with Dynamic Time Warping under a Sakoe–Chiba band and clustered with HDBSCAN, separately within each inclination band. Profiles not assigned to any cluster are labelled as noise rather than forced into a group.
4. **Catalogue compilation.** The groups are assembled into a printable document, one page per group, with the constituent profiles arranged for visual inspection.

## Installation

Requires Python 3.9 or later.

```
pip install -r requirements.txt
```

Two notes on dependencies:

- `tkinter` is used for the interface. It ships with Python on Windows and macOS, but on some Linux distributions it is a separate system package (`python3-tk` on Debian and Ubuntu).
- `dtaidistance` should be installed with its compiled C backend, otherwise the computation of the dissimilarity matrices falls back to pure Python and becomes orders of magnitude slower. Verify with:

```
python -c "from dtaidistance import dtw; print(dtw.try_import_c())"
```

## Usage

```
python GUI_Pipeline_DTW_1.0.py
```

The interface opens with one panel per stage. Set the working directory first: the program reads its inputs from that folder and writes all outputs there.

**Input.** Profile drawings as individual raster images, one vessel per file, with the profile rendered as a filled or closed outline against a light background. Drawings should be oriented with the lip at the top.

**Output.** The working directory receives the extracted outlines, `wall_angles.csv` with the inclination and preserved height of every profile, one dissimilarity matrix per inclination band (`dtw_matrix_<band>.npy`), `typology_clusters.csv` with the group assignment of every profile, MDS and rim-overlay plots for each band, `typology_summary.txt` with the counts and the parameter values used, and the compiled catalogue.

## Parameters

All parameters are exposed in the interface. The values used for the published application were:

| Stage | Parameter | Value |
|---|---|---|
| 1 | Contour smoothing window | 7 |
| 2 | Wall measurement zone | lower 60% of profile height |
| 3 | Angular threshold | 5° either side of vertical |
| 3 | Minimum preserved height | 400 px |
| 3 | Rim depth retained | 400 px |
| 3 | Resampling points | 256 |
| 3 | DTW band (Sakoe–Chiba) | 10% of sequence length |
| 3 | HDBSCAN minimum cluster size | 8 |
| 3 | HDBSCAN minimum samples | 3 |
| 3 | HDBSCAN cluster selection | leaf |
| 3 | Minimum band size for partitioning | 15 |

Drawings were scanned at 300 dpi, so 400 px corresponds to approximately 34 mm.

Two points are worth keeping in mind when changing these values. The rim depth and the minimum preserved height interact: when the two are equal, every retained profile yields a full-length curve and no truncation occurs. And the outcome is sensitive to the HDBSCAN parameters, `min_samples` in particular — inspect the MDS and overlay plots before taking any partition at face value.

## Citation

If you use this code, please cite the accompanying paper. See `CITATION.cff`.

## License

MIT. See `LICENSE`.
