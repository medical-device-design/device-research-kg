# Study plan: *The Elements of Statistical Learning*

Dr. Romanelli asked us to study *The Elements of Statistical Learning* and to take part seriously. This is our plan
for the spring 2027 semester. It covers what we will read, who leads each week, the exercises we will do, how each
chapter applies to our product code × year data, and our attendance commitments.

**Book.** Hastie, Tibshirani and Friedman, *The Elements of Statistical Learning*, 2nd edition (Springer, 2009).
The authors provide a free PDF on their site: <https://hastie.su.domains/ElemStatLearn/>.
*An Introduction to Statistical Learning* (James et al., with Python labs) is an optional companion for the
mathematics. ESL is the book we commit to.

## Why this book, for this project

The project's prediction unit is an **FDA product code × year** (see `docs/PLAN.md` §1 and the model handoff).
This semester we only prepare that table; we do not train models yet. The chapters below match the decisions we will
face when we do:

| Decision in our project | Where ESL addresses it |
|---|---|
| Inputs F1 (numeric signals per code-year), F2 (mechanism categories), F3 (risk measures) | Ch. 3 (linear models, shrinkage), Ch. 5 (basis expansions) |
| H1 failure-condition prediction (binary or ordinal) | Ch. 4 (logistic regression, LDA), Ch. 9–10 (trees, boosting) |
| H2 failure-mechanism prediction across nine classes | Ch. 4.4 (multinomial logistic), Ch. 10 (boosting with multiclass loss) |
| H3 risk estimate (counts without exposure denominators) | Ch. 3, Ch. 10 (loss functions for counts); Ch. 7 (honest error estimates) |
| Training on earlier years and testing on later ones, with no leakage | Ch. 7 (model assessment; 7.10.2 "the wrong and right way to do cross-validation") |
| Exploratory analysis *before* preprocessing (Dr. Romanelli's 4th comment) | Ch. 14 (clustering, PCA, association rules) |
| Many problem codes and few product codes with data | Ch. 18 (p ≫ N, lasso, multiple testing) |

## Weekly schedule and owner rotation

Each week has one **owner** who leads the Thursday discussion. Owners rotate in the order Prabhjot → Mustafa →
Joshua → Ajay, so each of us leads 3–4 times. **Everyone reads every assigned section**; the owner goes deeper.

| Week | Reading | Owner | Exercise from the book | Exercise on our data |
|---|---|---|---|---|
| 0 (winter break) | Ch. 1; Ch. 2.1–2.3 (least squares vs nearest neighbours) | Prabhjot | Ex. 2.8 (linear regression vs k-NN on the zip-code 2s and 3s) | Plot recall counts per product code per year for 10 codes; describe what a k-NN predictor of next year would do |
| 1 | Ch. 2.4–2.9 (decision theory, curse of dimensionality, bias–variance) | Mustafa | one exercise chosen by the owner | How many product codes have enough non-zero years to learn anything? Tabulate codes by number of observed years |
| 2 | Ch. 3.1–3.4 (least squares, subset selection, ridge, lasso) | Joshua | one exercise chosen by the owner | Fit ridge and lasso on log(1 + next-year MDR count) using this year's signals, **training years only**; report which features survive |
| 3 | Ch. 3.5–3.9 (PCR, PLS, comparison); Ch. 5.1–5.2 skim | Ajay | one exercise chosen by the owner | Do the F1 signals collapse to a few components? PCA loadings on the code-year table |
| 4 | Ch. 4.1–4.4 (linear classification, LDA, logistic regression) | Prabhjot | one exercise chosen by the owner | Try one possible draft of H1, "any recall next year" (the real H1 definition is still open): logistic baseline vs "same as last year" |
| 5 | Ch. 4.4–4.5 (multinomial logistic, separating hyperplanes) | Mustafa | one exercise chosen by the owner | Draft H2: class counts for the nine mechanism classes. How imbalanced are they? Which classes are too rare to learn? |
| 6 | Ch. 7.1–7.7 (bias, variance, optimism, AIC/BIC, effective parameters) | Joshua | one exercise chosen by the owner | Write the H1/H2 evaluation protocol: training years, validation years, locked test year |
| 7 | Ch. 7.10–7.12 (cross-validation, bootstrap) | Ajay | reproduce the 7.10.2 example (wrong vs right CV) | Show on our table why random k-fold over code-years leaks the future; compare with rolling-origin validation |
| 8 | Ch. 9.1–9.2 (additive models, trees); 9.6 (missing data) | Prabhjot | one exercise chosen by the owner | Missing vs observed zero: how trees treat a code that had no Canadian coverage that year |
| 9 | Ch. 10.1–10.10 (boosting, loss functions, gradient boosting) | Mustafa | one exercise chosen by the owner | Which loss fits H3 counts (squared, Poisson-type, Huber)? Why counts without exposure limit what H3 can mean |
| 10 | Ch. 10.11–10.14 (right-size trees, regularisation, interpretation, partial dependence); Ch. 15 skim | Joshua | one exercise chosen by the owner | Partial-dependence plan: how we would explain a prediction to a user on a category page |
| 11 | Ch. 14.1–14.3 (association rules, cluster analysis) | Ajay | one exercise chosen by the owner | Cluster product codes by their profile of IMDRF device-problem codes (Health Canada); do clusters match the nine mechanism classes? |
| 12 | Ch. 14.5–14.6 (principal components, curves, NMF) | Prabhjot | one exercise chosen by the owner | NMF of the code × problem-code matrix as an alternative to hand-made mechanism classes |
| 13 | Ch. 18.1–18.4, 18.7 (high-dimensional problems, multiple testing) | Mustafa | one exercise chosen by the owner | If we compare hundreds of problem codes across categories, how many "findings" would appear by chance? Apply FDR control |
| 14 | Review | all | – | Each of us presents one method applied to the table, with the honest test error from week 6–7's protocol |

"One exercise chosen by the owner" means the owner picks one end-of-chapter exercise by the Tuesday before the meeting
and posts it. We will ask Dr. Romanelli whether he wants to assign specific exercises instead.

**Rules for the data exercises.** They are for learning, not results. They use the product code × year table from
`hub/category_year/` only after it passes its tests. They always hold out the latest years. They are never reported as
model performance, and they keep observed zeros and missing values apart, as the handoff requires.

## How each chapter applies to the product code × year data

- **Ch. 2–3, linear methods and bias–variance.** The table is wide and short. There are about 7,400 FDA product codes
  (7,393 on FRINK), but data is thin for most of them: in the October FDA catalog, only 1,550 of the 5,177 codes with
  510(k)/PMA-type records have 20 or more records (`kg_data_quality.ipynb`, §9). Least squares will overfit.
  Ridge and lasso tell us which F1 signals carry information. k-NN shows how fast "similar codes" stop being similar
  as features grow (curse of dimensionality).
- **Ch. 4, classification for H1/H2.** Logistic regression is the baseline any later model must beat. LDA's
  equal-covariance assumption is a useful test of whether mechanism classes are separable at all. We must report
  per-class support and macro-F1 for H2, as the handoff requires.
- **Ch. 7, model assessment and temporal validation.** This is the most important chapter for us. Code-years are not
  independent: the same code appears every year, and reports arrive late. Error must be estimated by training on
  earlier years and testing on a locked later year. Preprocessing, such as scaling and category merging, must be fit
  on training years only. Section 7.10.2 is exactly the leakage the October report did not discuss.
- **Ch. 9–10, trees and boosting.** These handle mixed feature types, interactions and missing values (9.6), and they are the
  likely strong baselines. Partial dependence (10.13) gives the "why" a category page needs.
- **Ch. 14, unsupervised learning for exploratory analysis.** Clustering failure-mode profiles (IMDRF problem codes
  per product code) is the exploratory step Dr. Romanelli asked for *before* we fix categories. It can show whether
  the nine H2 mechanism classes are supported by the data or need to change.
- **Ch. 18, high-dimensional problems.** Problem codes (608 Medical Device Problem codes in the Health Canada table), MeSH terms and CWE
  weaknesses give far more features than product codes with data. The lasso, nearest-shrunken-centroid ideas and FDR
  control (18.7) keep us from reporting chance patterns as findings.

## Participation commitments

1. **Thursday 1:00 PM meetings (CSC-185).** All four of us attend every week. If one of us cannot attend, they tell the team and
   Dr. Romanelli in advance and send their notes and questions in writing before the meeting.
2. **Preparation.** By Tuesday 9 PM the week's owner posts a one-page summary, the chosen exercise and two discussion
   questions as a GitHub issue labelled `study` in `medical-device-design/device-research-kg`. Everyone else comments
   with at least one question or correction before Thursday.
3. **Exercises.** Everyone attempts the book exercise. The owner presents a worked solution. Data exercises are code in
   the repository, reviewed through a pull request like any other code.
4. **Record.** Each issue records who attended and which exercises each person submitted. This gives Dr. Romanelli
   a simple way to check participation.
5. **Questions to Dr. Romanelli.** We collect questions we cannot resolve as a team and bring them to him at the
   meeting, instead of guessing.
