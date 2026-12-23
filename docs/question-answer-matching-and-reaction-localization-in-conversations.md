# Question–Answer Matching and Reaction Localization in Conversations

[简体中文](对话中的问答匹配与反应定位.md) | **English** | [Project home](../README.en.md) | [User guide](使用说明.md#反应过程) | [Results of all five experiments](#results) | [Datasets](#datasets)

## Abstract

When we replayed an interview, ParaCue showed only the first 2.432 seconds of a 44.128-second answer. Revising the segmentation rules recovered the full answer. Matching answers to earlier questions posed a separate problem. In 20 AMI meetings, other utterances intervened between the question and the answer in 161 pairs. The original rules missed all of them.

We trained a model to find the question among the preceding eight utterances using word choice, gaps between utterances, and speaker changes. On utterances reconstructed from manual transcripts, the model recovered 75 of 416 pairs, 13 more than the original rules. **F1 rose from 16.92% to 26.00%, and false matches per hour fell from 22.42 to 7.56.** After we simulated word errors, timing shifts, and incorrect speaker labels, the F1 advantage shrank from 9.08 to 1.01 percentage points. The workbench retains the original rules and uses the model only to suggest questions when users correct English answers.

An answer may contain many changes, but the details panel previews just two. We trained personalized forecasting models to flag movements that differed from a person’s recent behavior. Across three facial actions, forecasting loss fell by **7.74% on IFADV and 7.13% on AMI** relative to simple statistical baselines. Merging the model’s detections into the existing list recovered just 1 additional smile offset. We then used the detections to rank previews, giving priority to smiles accompanied by lip corner movement in the same direction. In a retrospective analysis on the same data, hits across 203 preview slots rose **from 79 to 89**.

## 1 Model architecture and selection

The [previous report](facial-expression-recognition-and-multimodal-sentiment-analysis.md) evaluated facial expression recognition and clip-level sentiment classification. Here we follow the order in which someone reviews an interview: first find the question an answer addresses, then locate the changes within that answer.

### 1.1 Question–answer matching (Experiment C)

For each utterance, the model looks back up to eight utterances. It scores each candidate pair on wording and on how the two utterances fit together in the conversation, then averages the scores with equal weights. It recommends the highest-scoring question only if the score reaches the threshold.

| Model | Inputs | Configuration |
|---|---|---|
| Bag-of-words logistic regression | Words, word pairs, and positions from both utterances hashed into 65,536 dimensions, plus 25 timing and turn-taking features | Regularization parameter C = 0.1 |
| Histogram-based gradient-boosted trees | 111 features including gaps, speech rate, intervening utterances, question form, answer opening, and lexical overlap | Tree depth 5, 112 boosting rounds |

With timing and speaker changes alone, no development-set threshold met both the precision and false alarm requirements.

### 1.2 Smile boundaries and audiovisual discrepancies (Experiments A and B)

**A. Smile onset and offset.** A speaker’s lip corners may move several times while an annotator marks a single sustained smile. Two causal residual convolutional layers read the most recent 1.4 seconds of signals. Three outputs predict whether the person is smiling now, whether a smile began in the past 400 ms, and whether one ended in that interval.

We sample every 200 ms. Each sample contains 48 features: 20 current facial measurements, 21 features describing recent changes and head movements, and 7 features from the mixed audio. Voice activity, energy, fundamental frequency, and signal availability describe the sound in the room. A track change, a missing observation, or a gap of more than 260 ms between face observations breaks the sequence. Both convolutional layers have 24 channels and a kernel width of 3. Dilation rates of 1 and 2 give a receptive field of 7 bins.

**B. Audiovisual discrepancies.** We trained two classifiers to retrieve clips that look positive but convey neutral or negative sentiment overall. One estimates the probability that annotators will rate the video alone as positive. The other uses audio and transcripts to estimate the probability that they will rate the whole utterance as neutral or negative. We rank clips by the product of these probabilities, highest first.

Inputs comprise 64 visual statistics, 28 audio features, and 8 features from automatic transcripts. The visual statistics draw on Conv16 scores, single-frame scores when history is insufficient, and continuous action measurements. Candidates included a pair of L2-regularized logistic regressions and a multitask neural network. The network compresses visual, acoustic, and lexical features to 16, 12, and 4 dimensions, respectively, then builds a 12-dimensional audio–text representation and a 16-dimensional joint representation. It learns branch scores, three-class clip sentiment, and the discrepancy label jointly.

### 1.3 Forecasting facial actions and volume for individual speakers (Experiments D and E)

When evaluating an entire exchange, we use a baseline from before the question. To locate the moment someone stops smiling after ten seconds, the baseline also needs to reflect those last ten seconds.

Both networks make a forecast every half second. They estimate the median and lower and upper bounds for the next second’s reading. The 27 inputs include recent measurements, differences relative to the last half second, the person’s historical quantiles, and the extent of valid history.

| Model | Forecast targets | Width of the single hidden layer | Total parameters across three seeds |
|---|---|---:|---:|
| D. Multi-target network | One network for lip corner pull (AU12), brow lowering (AU4), lip pressing (AU24), head movement, and volume | 24 | 2,241 |
| E. Single-speaker volume network | Volume only when the person is the sole speaker | 16 | 1,497 |

Experiment D yielded only 72 AMI volume windows from 3 people. When two people speak at once, the energy of the mixed audio often rises, making it hard to tell whose voice grew louder. For Experiment E, we drew a separate meeting sample to forecast volume during single-speaker speech.

## 2 Errors in the original methods and baseline results

### 2.1 An extra “A.” in the transcript cut 41 seconds from an answer

| Interview time | Original record and its effect |
|---|---|
| 24:09.280 | The interviewer begins the question. A question mark separates the final qualification into a new sentence. |
| 24:17.824 | The interviewee starts answering 256 ms after the qualification ends. |
| 24:20.256 | ParaCue ends the answer here, retaining only 2.432 seconds. |
| 24:20.832–24:21.408 | The transcription system produces a standalone “A.” with no speaker label. ParaCue splits the answer at this fragment even though the same person speaks on both sides. |
| 25:01.952 | Listening back confirms that the answer ends here, after 44.128 seconds. |

A second listening pass placed the start of the answer at about 24:17.9. The interviewee did not reappear on screen until 24:18.257. Assigning the utterance to the person visible at speech onset would have attributed it to someone else.

### 2.2 Candidate range and false alarms constrain question matching

Of the 416 annotated pairs in held-out AMI meetings, 391 fell within the eight-utterance lookback. Because each answer can take at most one question, the theoretical maximum was 389 matches. We retained all 416 pairs in the denominator.

Choosing the nearest preceding question produced just 100 correct matches in 1,041 suggestions. The original workbench rules cut false matches per hour from 82.75 to 22.42, but hits also fell to 62. In the 161 missed nonadjacent pairs, the intervening speech sometimes came from a third person and sometimes from the same speaker continuing their turn.

### 2.3 Baselines for movement localization, clip retrieval, and personal forecasting

| Experiment | Baseline | Main error or rationale for comparison |
|---|---|---|
| A. Smile boundaries | When two consecutive Deep32 frames reach 0.70, mark onset at the first frame. The workbench’s turning-point detector compares the second before and after a candidate. | Deep32 matched 145 of 276 boundaries and produced 467 extra alerts. We evaluated the playback detector separately because it can use subsequent frames. |
| B. Audiovisual discrepancies | Multiply the visual branch’s positive score by the audio–text branch’s nonpositive score. | In the previous evaluation, equal weighting and By tone each classified 22 of 44 discrepancy clips correctly. When recast as retrieval, the original ranking placed just 7 targets in the top 72 clips. |
| D. Personal forecasting | Select the best of 12 simple methods for each measure on the development set. Also test a network of the same width with four seconds of history. | The difference between the simple methods and the personalized model reflects both architecture and history length. The four-second network helps estimate the additional benefit of longer history. |
| E. Single-speaker volume | Of 14 simple methods, we selected a blend of the person’s recent mean (70%) and the preceding second’s mean (30%). The recent standard deviation adjusts the bounds. | Compare with D on the same single-speaker windows to measure the benefit of specialized training. |

Experiment D’s 12 simple methods combined six center estimates with two interval calibration methods. The center came from the last half second, the last second, four-second smoothing, the person’s historical median, their historical mean, or a weighted average of the last second and their historical median. We calibrated the bounds using either training residuals or the individual’s rolling residuals.

## 3 Training and optimization

### 3.1 Correcting segmentation before selecting a question

The segmentation rules first reattach a short qualifying clause that immediately follows a question. A short fragment with an unknown speaker can bridge two parts of an answer only under the following conditions.

- The same person speaks on both sides of the fragment, with at least one second of time-aligned speech on each side.
- The fragment consists of an isolated letter or a designated function word and lasts no more than 800 ms.
- Each gap lasts at most 900 ms, and the entire interval lasts at most two seconds. A clear interruption by another speaker or a break in the audio still splits the answer.

The fragment retains its text, timestamps, and unknown-speaker label.

For Experiment C, we kept all training candidates, including 1,825 reachable positive pairs and 163,063 negative pairs. Positives received five times the weight of negatives. On the development set we required at least 45% precision and at most 1.5 false alarms per 100 utterances with no corresponding question. We selected the qualifying threshold with the highest F1, approximately 0.53914.

### 3.2 Detecting smile boundaries and ranking clips by discrepancy

**Experiment A.** We averaged binary cross-entropy equally across the three outputs. The weight for positive samples was the square root of the ratio of negative to positive training counts. We masked the mixed audio with probability 24% during training and split sequences into blocks of 96 bins while retaining the preceding context. We used AdamW with a cosine learning-rate schedule from 0.003 to 0.00025 and weight decay of 0.035.

We trained each architecture for 60 epochs per seed across three seeds, saving checkpoints every three epochs. Development scores selected epoch 12. We averaged the outputs of the three networks, which together had 14,553 parameters. The smile-state threshold was 0.80. We placed markers at the end of the current bin when onset and offset scores first crossed 0.50 and 0.525 from below, respectively. Markers in the same direction had to be at least 800 ms apart.

**Experiment B.** A single source contributed 11 of the 22 discrepancy targets in training. For model selection we weighted average precision (AP) equally across two development sets. Higher AP indicates that targets tend to appear nearer the top of the list.

We compared 19 candidates: three linear methods and 16 neural configurations across four checkpoints. The networks used AdamW with a learning rate of 0.003 and batch size of 64. The product of two logistic regression scores achieved 22.23% development AP, narrowly ahead of the best neural combination (22.20%). The selected model had 105 parameters and an alert threshold of 0.69108, compared with 0.78236 for the original method.

### 3.3 Forecasting the next second from the preceding 90 seconds

Let $x_t$ be the median of valid readings from the same track in the half second beginning at time $t$. The model reads at most 90 seconds of history before $t$, requiring at least 16 valid half-second bins. It predicts the mean for the following second, $y_t=(x_t+x_{t+0.5})/2$. The forecast and observation must belong to the same continuous track. History starts over after a shot change.

Experiment D uses SiLU and 10% dropout in the hidden layer. The network outputs a median $m$ and two width parameters $a,b$. Separate bounds allow for asymmetric fluctuations.

$$
\hat y_{0.1}=m-\operatorname{softplus}(a),\qquad
\hat y_{0.5}=m,\qquad
\hat y_{0.9}=m+\operatorname{softplus}(b).
$$

For each quantile $q$, we subtract the prediction from the observation and divide by a preset magnitude of change to obtain the normalized error $e_q$. The units are 27, 30, and 27 percentage points for lip corner pull, brow lowering, and lip pressing, respectively, 18 degrees per second for head movement, and 5 dB for volume. The quantile loss for each window is

$$
L=\frac{1}{3}\sum_{q\in\{0.1,0.5,0.9\}}
\max\bigl(qe_q,(q-1)e_q\bigr).
$$

Overestimating and underestimating the median incur the same penalty. For the 90th percentile, setting the upper bound too low costs more. We also report the mean absolute error of the median forecast in each measure’s original units.

Experiments D and E both used AdamW with cosine decay from 0.004 to 0.0002, weight decay of 0.02, and a gradient norm limit of 2. We trained each architecture for 60 epochs, saving checkpoints every three epochs and averaging outputs across three seeds. When development losses differed by at most 1%, we preferred the simpler model with fewer inputs.

| Experiment | Training and candidates | Selection |
|---|---|---|
| D. Face and voice | We weighted the five losses equally. Candidates included a linear model, a four-second network, a network using personal history, and two networks that also used other measurements. | The two-layer network reached the lowest loss, 0.109469, at epoch 39. The single-hidden-layer personal history model scored 0.110526 at epoch 24, a difference of 0.965%. We chose the latter. |
| E. Single-speaker volume | We averaged windows within each corpus and weighted IFADV and AMI equally. We compared a short window, added personal volume history, added pitch, and tested both neural and linear models of the person’s mean and variability. | We used D’s quantile loss with a unit of 5 dB. We selected the epoch 15 network using only the person’s volume. |

### 3.4 Confirming movements against observed changes

If a model expects the corners of the mouth to drop while a person continues smiling, the observed value will exceed the forecast. To avoid flagging a sustained smile as another upward movement, the workbench applies three checks.

1. The observed mean for the next second must fall outside the prediction interval. Both half-second bins must deviate from the forecast median in the same direction.
2. Deviations must reach 27, 30, and 27 percentage points for lip corner pull, brow lowering, and lip pressing, respectively. Where blendshape readings are available, we exclude candidates that move in the opposite direction. For repeated triggers within two seconds for the same person and measure, we keep the first.
3. We compare the observed second before and after the candidate to confirm a change of the required magnitude in the same direction. We check volume only during confirmed single-speaker intervals. Both the deviation from the forecast median and the observed before–after change must reach 5 dB.

<a id="results"></a>

## 4 Results of the five experiments and baseline comparisons

Each row compares methods on the same samples. Higher F1 and AP are better, and differences are in percentage points. Lower quantile loss is better, and changes are percentages relative to the baseline. We calculated all differences before rounding.

| Experiment and evaluation setting | Metric | Baseline and score | New model | Change from baseline |
|---|---|---:|---:|---:|
| A. Smile boundaries, IFADV | Mean onset and offset F1 | Raw Deep32 readings 32.67% | 34.25% | **Up 1.58 percentage points** |
| A. Same smiles, playback comparison | Mean onset and offset F1 | Original turning points 42.76% | 34.25% | Down 8.51 percentage points |
| B. Audiovisual discrepancies, 714 Chinese clips | AP | Original continuous score 8.72% | 9.91% | **Up 1.19 percentage points** |
| C. Question matching, utterances reconstructed from manual transcripts | F1 | Original workbench rules 16.92% | 26.00% | **Up 9.08 percentage points** |
| C. Same meetings with word and speaker errors | F1 | Original workbench rules 15.02% | 16.03% | Up 1.01 percentage points |
| D. Three facial actions, IFADV | Quantile loss | Simple methods selected per action 0.09135 | 0.08428 | **Down 7.74%** |
| D. Three facial actions, AMI | Quantile loss | Simple methods selected per action 0.08881 | 0.08248 | **Down 7.13%** |
| E. Single-speaker volume, equally weighted corpora | Quantile loss | Weighted personal mean and preceding second 0.21298 | 0.20586 | **Down 3.35%** |
| E. Same volume windows compared with Experiment D | Quantile loss | Multi-target network 0.20258 | 0.20586 | Up 1.62% |

### 4.1 Question–answer matching (Experiment C)

**Manual transcripts.** The combined model recovered 16 of the 161 nonadjacent pairs missed by the original rules. Paired resampling across 5 meeting teams gave a 95% interval of +7.09 to +11.33 percentage points for the F1 gain.

| Unseen meetings, utterances reconstructed from manual transcripts | Hits / suggestions | Precision | Recall | F1 | False matches per hour |
|---|---:|---:|---:|---:|---:|
| Nearest preceding question | 100 / 1,041 | 9.61% | 24.04% | 13.73% | 82.75 |
| Original workbench rules | 62 / 317 | 19.56% | 14.90% | 16.92% | 22.42 |
| Bag-of-words logistic regression | 52 / 105 | 49.52% | 12.50% | 19.96% | 4.66 |
| Gradient-boosted trees | 44 / 91 | 48.35% | 10.58% | 17.36% | 4.13 |
| Equally weighted combination | 75 / 161 | 46.58% | 18.03% | 26.00% | 7.56 |

**Simulated transcription errors.** We randomly deleted about a tenth of the words in the segmented manual transcripts and replaced another tenth with common words. We shifted each utterance’s start and end together by up to 100 ms and assigned 587 utterances to the wrong speaker. We kept all 416 pairs, model weights, and thresholds fixed. We did not rerun speech recognition.

| Scoring condition | Original rules F1 | Combined model F1 | Result |
|---|---:|---:|---|
| Simulated errors as described above | 15.02% | 16.03% | Gain of 1.01 percentage points, 95% interval −2.79 to +5.76 |
| Also require the question end and answer start to each fall within 1.5 seconds of the manual boundary | 13.25% | 12.60% | Original rules scored higher |

**Transcript correction.** A user may already know that an utterance answers a question and want to find which question it addresses. We simulated this condition retrospectively on the manual transcripts of the same held-out meetings.

| Utterances left unmatched by the original rules | Utterances | Model suggestions | Correct questions |
|---|---:|---:|---:|
| All unmatched utterances | 10,033 | 83 | 36 |
| Subset manually confirmed as answers | 346 | 38 | 36 |

The model got 36 of 38 suggestions right only after a person had identified which utterances were answers. It made no suggestion for the other 308 answers. The workbench displays **Possible reply to** only when a user edits an English answer that has no linked question. The user decides whether to select and save the suggestion.

**Interview review.** On the uncorrected transcript, the revised segmentation rules joined the passages on either side of “A.”, extending the answer from 24:17.824 to 25:01.952. The matching model scored two preceding passages at 0.143 and 0.057. Both fell below 0.53914, so the model missed this question.

<a id="smile-boundaries"></a>

### 4.2 Smile onset and offset detection (Experiment A)

We matched detections one-to-one with manual boundaries for the same person, video stream, and direction of change. A match within 500 ms counted as a hit. We computed F1 separately for onsets and offsets, then averaged the two. Scoring used the marker position on the timeline. The delay before a marker appears depends on the algorithm.

| Method | Mean development F1 | Mean regression-set F1 | Onset hits / 136 | Offset hits / 140 | Extra alerts per minute |
|---|---:|---:|---:|---:|---:|
| Raw Deep32 readings | 40.87% | 32.67% | 77 | 68 | 10.92 |
| Original turning points | 44.22% | 42.76% | 75 | 65 | 5.59 |
| Three-head causal convolution | 50.52% | 34.25% | 63 | 52 | 6.52 |

The three-head network reduced extra alerts from 467 to 279 and boundary hits from 145 to 115. Relative to Deep32, mean F1 rose by 9.65 percentage points on the development set but just 1.58 points on the regression set, below the prespecified target of 3 points. The 95% interval for the difference was −3.45 to +6.86 percentage points.

**Weak smiles during speech.** We compared bins where both methods produced readings. Among 4,581 bins with speech but no smile, false alarms fell from 812 to 254. Among 1,012 bins with a weak smile during speech, detections fell from 861 to 480. One weak smile began at 03:17.000. Deep32 placed the marker at 03:17.320 and the new network at 03:17.800, exceeding the tolerance by 300 ms.

**Sources of error.** One video stream accounted for 108 boundaries. In a post hoc check excluding the entire group containing that stream, mean F1 for the three-head network fell to 23.34%, below Deep32’s 24.27%.

| Comparison | Mean regression-set F1 | Conditions |
|---|---:|---|
| Train on video alone | 28.86% | The selected epoch and thresholds also differed from the mixed-audio run that scored 34.25%. |
| Mask mixed audio at inference | 33.37% | Fixed model and thresholds. The full input scored 34.25%. |
| Mask facial changes and head movements at inference | 1.36% | Same controls. Boundary detection relied mainly on recent facial changes. |
| Change thresholds only | 32.43% | Compare against raw readings. |
| Average Deep32 scores every 200 ms | 27.66% | Smooth the readings. |
| Use separate entry and exit thresholds for lip corner movements | 30.80% | Detect entry and exit separately. |

The original turning-point detector had the highest mean F1 and fewest extra alerts per minute during playback. The workbench retains the original smile readings and turning-point algorithm.

### 4.3 Retrieving clips with audiovisual discrepancies (Experiment B)

| Method | Development AP | Regression-set AP | Hits / 44 | False alarms / 670 | False alarms among positive controls / 221 |
|---|---:|---:|---:|---:|---:|
| Original continuous score | 19.55% | 8.72% | 2 | 19 | 13 |
| Flag a positive visual prediction and a nonpositive audio–text prediction | 9.97% | 7.71% | 17 | 150 | 84 |
| Product of two logistic regression scores | 22.23% | 9.91% | 3 | 28 | 23 |

At their respective thresholds, the two logistic regressions retained the original 2 hits and found 1 more. They removed 5 previous false alarms and introduced 14, a net increase of 9. Within the top tenth of the ranking (72 clips), both methods found **7 targets**.

Paired resampling across 28 sources gave a 95% interval of −2.25 to +4.42 percentage points for the gain in regression-set AP.

| Metric | Adoption criterion | Observed |
|---|---:|---:|
| AP gain | At least 2 percentage points | 1.19 percentage points |
| Recall | At least 10% | 3/44 (6.82%) |
| False alarm rate on positive controls | At most 10% | 23/221 (10.41%) |

The method missed all three criteria. The workbench retains its original **Audio and video** comparison.

- **Post hoc check.** At epoch 60, one neural configuration took the geometric mean of the discrepancy score and the product of the two branch scores, reaching 17.02% AP on the regression set. Its development scores were 24.27% and 12.71%, averaging below the original method. It recovered just 4 clips at the development threshold, so we kept the original selection.
- **Removing the largest source.** After excluding the source that contributed 322 training clips and 11 targets, all 12 alerts from the linear method on the regression set were false alarms.
- **Transfer to English.** We applied the Chinese thresholds directly to 41 sarcastic clips with usable audio and video and 23 positive controls from MUStARD++. Neither continuous score triggered an alert.

### 4.4 Forecasting facial actions (Experiment D)

The workbench now forecasts lip corner pull, brow lowering, and lip pressing. The table weights the quantile losses for these three actions equally.

| Data | Simple baseline | Four-second network | Personal history network | Loss reduction vs. simple baseline |
|---|---:|---:|---:|---:|
| IFADV development | 0.09378 | 0.09173 | 0.08670 | 7.56% |
| IFADV fixed regression set | 0.09135 | 0.08543 | 0.08428 | 7.74% |
| AMI cross-corpus evaluation | 0.08881 | 0.08095 | 0.08248 | 7.13% |

The 95% intervals for loss reduction relative to the simple baselines were 5.51% to 10.18% on IFADV and 4.87% to 9.89% on AMI. Mean absolute error of the median forecast fell from 6.98 to 6.82 percentage points on IFADV and from 7.09 to 6.74 percentage points on AMI.

**History length.** The four-second network accounted for most of the gain. Adding up to 90 seconds of personal history lowered IFADV loss by another 1.35% but raised AMI loss by 1.89%. On AMI, the four-second network also had the smaller median forecast error at 6.63 percentage points. Both networks had the same width, but their input parameter counts and the epochs selected on the development set differed.

**Head movement and pitch.** Development loss for head movement was 1.91% higher than the simple baseline and 1.27% higher than the calibrated personal median. Although loss fell by 13.90% and 15.58% on the two follow-up sets, we followed the development results and kept the original head movement algorithm. Pitch had just 36 valid training windows and 6 development windows, so we excluded it before fitting.

**Movement localization.** Of 322 candidate facial movements on the IFADV regression set, 39 had observed changes below threshold. We matched lip corner movements one-to-one with annotated smile boundaries by person and direction. Experiment D extended the one-second target window by 500 ms on each side. Experiment A allowed 500 ms on each side of a single time point.

| Processing stage | Alerts | Matched onsets | Matched offsets | Coverage |
|---|---:|---:|---:|---:|
| Original turning points | 379 | 81 | 74 | 56.16% |
| Initial model screening alone | 186 | 61 | 35 | 34.78% |
| After checking observed changes | 166 | 57 | 33 | 32.61% |
| After merging with original turning points and removing duplicates | 385 | 81 | 75 | 56.52% |

Of 166 confirmed records, 160 overlapped with existing turning points. The six additions matched just one more smile offset. In conversation 22, the program marked it at 02:26.000 and the annotator at 02:26.180. Coverage rose by 0.36 percentage points, with a 95% interval of 0 to 1.47 percentage points from resampling seven conversation groups. Under Experiment A’s point-based criterion, hits rose from 140 to 141. The extra hit was the same offset.

<a id="preview-order"></a>

### 4.5 Prioritizing previews with matching lip corner movements

Of the original 379 turning points, 308 involved smiles. In 135 cases, the same person’s lip corners also moved in the same direction within one second on either side. Of these, 70 matched the manual annotations, compared with 52 of the other 173. The details panel therefore prioritizes the first group for preview. The full list remains chronological. User-selected records, audio events, and gestures keep their original preview positions.

The simulation considered only smiles and lip corner movements in 20-second windows. Each of the 109 windows containing records showed up to two previews, totaling 203 slots.

| Hit criterion | First two in chronological order | Prioritize matching lip corner movements |
|---|---:|---:|
| One-second window extended by 500 ms on each side | 79 | 89 |
| Stricter midpoint criterion | 71 | 82 |

Previews changed in 29 windows. Of these, 13 gained hits and 5 lost hits. The ranking rule and retrospective evaluation used the same annotations. In real conversations, exchange boundaries determine both the duration and the available records. The next evaluation should freeze the rule and compare hit counts at the same preview budget on a separate set of complete exchanges.

### 4.6 Forecasting volume during single-speaker speech (Experiment E)

| Evaluation set | People / windows | Simple baseline loss | Experiment D loss | Experiment E loss | Absolute error of median forecast, baseline → E |
|---|---:|---:|---:|---:|---:|
| IFADV fixed regression set | 12 / 438 | 0.22321 | 0.21526 | 0.21943 | 3.372 → 3.343 dB |
| AMI held-out meetings | 8 / 769 | 0.20276 | 0.18991 | 0.19228 | 3.181 → 3.045 dB |

Relative to the simple baseline, loss fell by 1.69% on IFADV (95% interval −1.04% to +7.18%) and by 5.17% on AMI (interval +0.36% to +8.32%). The three held-out meetings improved by 0.36%, 5.47%, and 8.32%, respectively. Averaging the losses with equal weights for the two corpora before calculating the relative reduction gave 3.35%.

The specialized network E outperformed D on both development sets but trailed it by 1.94% and 1.25% on the two follow-up sets. A variant that included pitch also slightly outperformed the selected model. The workbench adopted the lightweight model E under the prespecified criteria. It improved on the simple methods by at least 3% on average and stayed within 3% of D on each set. Future evaluations should compare directly against D.

After the single-speaker and volume checks in Section 3.4, 33 of 52 IFADV candidates and 53 of 73 AMI candidates remained. When we placed all speakers from each session on one timeline, the program discarded 14 half-second bins involving two people. The number of usable windows across development and follow-up sets fell from 2,781 to 2,775. Of 201 confirmed records, 1 shifted half a second later without changing direction.

### 4.7 Interview playback test

We replayed the same interview record and verified that all original question–answer link fields remained intact. The table counts visible turning points after the workbench removed duplicates.

| Interview interval | Original reaction segments | Original turning points | After merging | Added facial actions | Added volume changes |
|---|---:|---:|---:|---:|---:|
| 10:00–20:00 | 20 | 147 | 181 | 27 | 7 |
| 23:00–26:00 | 7 | 64 | 75 | 7 | 4 |
| Total | 27 | 211 | 256 | 34 | 11 |

Of the 45 additions, 11 lacked a complete question–answer pair. Clicking one jumps directly to the original footage. This review checked record merging and navigation in the desktop app. We have yet to assess the accuracy of each alert.

During the 41 seconds missing from the answer in the opening example, the lip corners of the face labeled F1 began to rise at **24:36**. The reading reached 69.58% at 24:37 and returned to the person’s usual range at 24:37.500. The workbench merged this movement with the existing smile record. Clicking 24:36 replays it.

The entire exchange shares a baseline drawn from up to five minutes of the same continuous segment before the question. For video, the workbench prioritizes frames of the same person with a similar mouth shape and viewing angle. For audio, it uses only intervals when that person speaks alone. All 44 seconds of matched footage in this example preceded the question. The median lip corner reading was 15.76%, **53.82 percentage points** below the peak. Since we had yet to confirm whether F1 was speaking, we assigned the action only to that face.

At 24:47, the same person pressed their lips together. The recording lets the reviewer listen to the sounds being articulated at that moment. At 25:12.500, the shot cut to another face, and subsequent movements were recorded under the new face ID.

<a id="datasets"></a>

## 5 Data sources and protocols

| Experiment | Training | Development | Evaluation |
|---|---|---|---|
| A. Smile boundaries | IFADV, 8 conversations, 301 smiles | 3 conversations, 84 smiles | 8 conversations, 136 onsets and 140 offsets |
| B. Audiovisual discrepancies | CH-SIMS, 526 clips | Two sets of 349 and 231 clips | Retrieve 44 targets from 714 clips |
| C. Question matching | AMI, 97 meetings | 20 meetings | 416 pairs from another 20 meetings |
| D. Facial changes | IFADV, 7,968 windows per measure | 2,058 windows per measure | 4,875 IFADV and 3,642 AMI windows per measure |
| E. Single-speaker volume | 1,214 IFADV and 1,895 AMI windows | 295 and 1,279 windows, respectively | 438 and 769 windows, respectively |

We defined adoption criteria before the experiments. We selected models, epochs, and thresholds on the development sets and froze them before scoring. Conversations with participants in common stayed in the same group. We split meetings by team or series and film and TV clips by source. IFADV and CH-SIMS material used in earlier work served as fixed regression sets. Each AMI task had its own split.

Adjacent forecast windows overlap by half, and errors often cluster within conversations. We estimated 95% intervals from 5,000 paired bootstrap samples drawn by conversation group, meeting team, or source, using the same observations for both methods in each draw.

### 5.1 AMI meetings and interview records

Meeting audio, video, and question–answer annotations came from the AMI Consortium’s [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/download/), used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

- **Question–answer matching.** We kept only direct question–answer links across speakers (Elicit-Inform → Inform). We removed punctuation, reconstructed utterances from each speaker’s word timestamps, and mapped the annotations onto the new segments. The 20 held-out meetings contained 437 eligible links. After resegmentation, 21 coincided with other links, leaving 416 pairs.
- **Volume forecasting.** Experiment E used a separate sample of 18 AMI meetings, taking seconds 30 through 630 of each. We grouped complete series and participants together, allocating 10 meetings to training, 5 to development, and 3 to the held-out set.
- **Interview playback.** Error analysis and playback used only two intervals from the existing interview record, 10:00–20:00 and 23:00–26:00, totaling 13 minutes.

### 5.2 IFADV conversations and selection of single-speaker intervals

Spontaneous conversations came from [IFADV](https://www.fon.hum.uva.nl/IFA-SpokenLanguageCorpora/IFADVcorpus/). We derived smile boundaries from the [extended IB annotations](https://zenodo.org/records/14759144). Both smiling and laughter counted as visible smiles. We used the original annotations for current state and merged adjacent intervals separated by at most 200 ms when computing boundaries.

The 15 video streams in the fixed regression set totaled 42 minutes 47 seconds. Merging yielded 141 smiles, 135 of them complete. When a person was already smiling at the start of a clip or still smiling at its end, we counted only the visible boundary. This gave 136 onsets and 140 offsets.

Experiment E used IFADV speaker annotations and AMI word timestamps to exclude overlapping speech. The same person had to speak alone for at least 350 ms in each half-second bin. We retained a window only if this held for two consecutive seconds and the preceding 90 seconds contained at least eight seconds of valid speech from that person alone. This evaluation used known speaker identities. The workbench’s automatic speaker diarization is evaluated separately.

### 5.3 Audiovisual discrepancies in Chinese and sarcasm in English

In [CH-SIMS v2(s)](https://arxiv.org/abs/2209.02604), retrieval targets had a visual score above zero and an overall score at or below zero. Positive controls scored above zero on both. One of the original 715 clips lacked usable speech. The remaining 714 included 44 targets and 221 positive controls. Three clips without automatic transcripts still counted in scoring. We used [MUStARD++](https://github.com/cfiltnlp/MUStARD_Plus_Plus) to test how often thresholds selected on Chinese data triggered alerts on English sarcasm and positive controls.

### 5.4 Workbench implementation

[Question matching and personal baselines](../engine/src/emotionscope/analysis/responses.py), [question suggestions](../engine/src/emotionscope/analysis/question_hint.py), [personalized forecasts](../engine/src/emotionscope/analysis/forecast.py), [single-speaker volume](../engine/src/emotionscope/analysis/response_voice.py), [turning-point confirmation](../engine/src/emotionscope/analysis/response_moments.py), [record merging](../desktop/src/responseMoments.ts), and [preview ranking](../desktop/src/turnPreview.ts).
