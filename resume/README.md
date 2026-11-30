# Resumes

Resumes are personal, so the PDFs and their HTML sources are git-ignored. Only the builder is shared.

* `resume_MAIN.html` -> `<First>_<Last>_Resume_MAIN.pdf` is the default resume (point `resume_pdf` in
  `config/profile.yaml` at it).
* JD-specific versions: `resume_<name>.html` -> `<First>_<Last>_Resume_<name>.pdf`.

```
python resume/build.py MAIN               # build + check: 1 page, ATS-safe characters
python resume/build.py new java-backend   # copy MAIN as a starting point for a JD version
python resume/build.py java-backend
python resume/build.py list
```

Write the resume as plain HTML (one column, standard headings, no icons) so ATS software can read it.
