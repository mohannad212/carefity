# Exercise demo frames

Two frames per exercise (`0.jpg` start position, `1.jpg` end position), named by the id in an
exercise's `media_key` (`fedb/<id>`). The app crossfades them as a simple loop.

Source: [free-exercise-db](https://github.com/yuhonas/free-exercise-db), released into the
public domain under the [Unlicense](https://unlicense.org) (prd/06 §11: copied because the
licence allows it, and recorded in each exercise's `licence`). Fetch or refresh with
`python scripts/fetch_exercise_media.py`.

Exercises with no close match in the dataset have no `media_key` and show no demo until we
commission or license one.
