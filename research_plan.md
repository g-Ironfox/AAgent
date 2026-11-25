# Diffusion-Based Representative Word Selection on Co-occurrence Graphs

## Target

EACL 2027 workshop. The 15 December 2026 deadline is confirmed for several workshops, but the exact target must be selected from the workshop CFP. LInDA is currently a poor fit unless the paper includes a linguistic resource/annotation and a downstream task; its CFP explicitly requires both. AfricaNLP, Slavic-NLP, Field Matters, or a future information-retrieval/representation workshop require corresponding data and framing. Do not assume “EACL 2027 Workshops” is one venue.

## Central problem

Given a document and its candidate word set, select at most K words that provide a compact, graph-aware representation of the document. We define representative words operationally by their ability to reconstruct the document's content distribution after diffusion on a word co-occurrence graph. Human keyphrase labels are used as an external validity target, not as the mathematical definition of diffusion.

## Formalization

For document d, construct a weighted word graph G_d=(V_d,A_d), with normalized Laplacian L_d. Let the normalized term-frequency distribution be

p_d(j) = TF(v_j,d) / sum_k TF(v_k,d).

For candidate v_i, let e_i be the one-hot seed and define a nonnegative diffusion response

z_i = h(L_d)e_i,   q_i = z_i / (1^T z_i).

Candidate methods for h include heat diffusion h_t(L)=exp(-tL), resolvent h_tau(L)=(I+tau L)^(-1), and Katz/random-walk variants with their stability conditions stated explicitly.

Select a sparse mixture a over candidates:

min_{a >= 0} D(sum_i a_i q_i, p_d) + lambda ||a||_1,

with either sum_i a_i=1 or ||a||_0 <= K. The selected words are those with nonzero a_i or the greedy marginal-gain ranking. D should be reported as JS divergence and, in an ablation, squared error.

## Claims to test

1. Diffusion responses encode graph coverage that TF alone cannot represent.
2. Sparse reconstruction selects words with broader or more complementary document coverage than scalar centrality ranking.
3. Diffusion scale controls a measurable coverage/redundancy tradeoff.
4. Reconstruction quality has a positive but imperfect relationship with human keyphrase agreement; failures expose when co-occurrence is not a reliable proxy for topical importance.

## Baselines

- TF and TF-IDF top-K
- weighted degree
- TextRank/PageRank
- Katz centrality
- greedy reconstruction with Q=I (no graph diffusion)
- heat diffusion and resolvent diffusion
- oracle/upper-bound variants only where methodologically valid

## Evaluation

Intrinsic representation: JS reconstruction divergence, TF reconstruction error, coverage of non-stopword mass, redundancy among selected words.

External task: exact and stemmed/normalized matching against the dataset's human keyphrases; Precision@K, Recall@K, F1@K, MAP/NDCG. Report candidate recall separately because absent gold phrases cannot be extracted.

Use at least two datasets with different document types, e.g. Inspec abstracts and SemEval-2010 scientific articles. Keep graph construction and candidate rules fixed per dataset. Tune t/tau/window only on a development split; freeze them for test. Report bootstrap confidence intervals and paired document-level tests where possible.

## Essential ablations

- no diffusion (Q=I)
- different window sizes and edge weights
- heat vs resolvent vs Katz
- TF target vs TF-IDF target
- one-word scoring versus sparse joint selection
- varying K and diffusion scale
- degree-matched/randomized graph control if feasible

## Paper structure

1. Introduction: keyword labels are incomplete; scalar graph ranking ignores coverage; propose a reconstruction-based operational definition.
2. Related work: keyphrase extraction, TextRank/Katz, graph signal processing and diffusion kernels, sparse document representation.
3. Problem formulation and graph diffusion.
4. Sparse representative-word selection.
5. Experimental setup and benchmark limitations.
6. Results: reconstruction, human-label agreement, ablations, failure analysis.
7. Spectral interpretation and limitations.
8. Conclusion.

## Positioning constraint

Do not claim that keyword extraction is inherently a heat process. Claim that diffusion is a testable representation of graph-mediated content coverage, and evaluate whether that representation predicts useful document representatives and human keyword judgments.

## Immediate work

Implement one document-level prototype with Q=I, heat diffusion, TextRank, Katz, and greedy sparse reconstruction; produce reconstruction and human-label tables before expanding the method.
