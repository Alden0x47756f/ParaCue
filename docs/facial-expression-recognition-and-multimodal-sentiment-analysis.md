# Facial Expression Recognition and Multimodal Sentiment Analysis

[简体中文](面部表情识别与多模态情绪倾向分析.md) | **English** | [Project home](../README.en.md) | [Evaluation summary](evaluation.md) | [Classification and event counts](evaluation.json) | [Results](#results) | [Datasets](#datasets)

## Abstract

Our first approach used Py-Feat to classify facial expressions frame by frame, then assigned each clip the majority label. On CREMA-D, it labeled 42 of 119 sad clips as neutral. When we used the same approach to classify the sentiment of an utterance, it identified only 77 of 344 negative clips in CH-SIMS.

Frame voting discards the order in which facial movements occur. We froze the Py-Feat weights and trained **Conv16** to recognize the current expression from the preceding four seconds of readings for the same face. To interpret a complaint delivered with a smile, we also need to hear the speaker’s tone and know what they said. We trained separate visual and audio–text classifiers, giving half the weight to the video and the other half to the audio and automatic transcript together.

| Task and test set | Method | Frame voting, macro F1 | Method, macro F1 | Gain (percentage points) | Net gain in correct clips |
|---|---|---:|---:|---:|---:|
| Six expressions, CREMA-D visual votes, 1,073 clips | Conv16 (default) | 56.71% | 65.97% | **+9.27** | +76 |
| Six expressions, RAVDESS cross-corpus test, 1,055 clips | Conv16 (default) | 61.57% | 74.23% | **+12.67** | +136 |
| Three sentiment classes, CH-SIMS v2(s), 715 clips | Equal weighting (default) | 39.70% | 57.06% | **+17.36** | +154 |
| Three sentiment classes, same Chinese clips | By tone (optional) | 39.70% | 57.85% | **+18.15** | +163 |

Holding the visual classifier fixed, adding audio and automatic transcripts raised macro F1 from 51.09% to 57.06% (**+5.97 percentage points**). The combined model correctly classified 57 more negative clips and 5 fewer neutral clips. The number of correct positive predictions stayed the same.

Each row compares the method with Py-Feat majority voting on the same clips. Macro F1 is the arithmetic mean of the class F1 scores. We calculated differences before rounding.

## 1 Model architecture and selection

### 1.1 Conv16 for real-time expression recognition

YuNet locates faces. For each frame, Py-Feat 2.8 produces 29 values per face: seven expression scores, 20 facial action units (AUs), valence, and arousal. We take up to four seconds of readings for the same face through the current frame and interpolate them to 24 steps using their timestamps.

Conv16 combines the readings from each frame into 16 channels, then applies a temporal convolution to each channel separately. The classifier uses both the mean and the maximum over the window to capture sustained changes and brief peaks.

| Operation | Output shape, time first | Trainable parameters including biases |
|---|---:|---:|
| Width-1 convolution, 29 → 16, SiLU | 24 × 16 | 480 |
| Depthwise convolution, width 5, padding 2 | 24 × 16 | 96 |
| Width-1 convolution, 16 → 16, SiLU | 24 × 16 | 272 |
| Concatenate temporal mean and maximum, dropout 0.15 | 32 | 0 |
| Linear classifier, 32 → 6 | 6 | 198 |
| **Total** | | **1,046** |

The convolution uses symmetric padding within the available window. We still interpolate shorter histories to 24 steps, so the same five steps span less time. After a track change or a gap of more than 260 ms between readings, the model waits for at least eight new valid observations.

We ranked models by mean validation macro F1 over three random seeds. When temporal models differed by less than 0.5 percentage points, we preferred the smaller one. We then chose the seed with the median validation score.

| Candidate | Trainable parameters | Validation macro F1 (%), mean ± SD | Macro F1 after shuffling frames (%) |
|---|---:|---:|---:|
| Linear classifier on means and standard deviations | 354 | 65.50 ± 0.05 | 65.50 |
| GRU using only the seven expression scores | 1,398 | 65.10 ± 1.26 | 63.46 |
| Conv16 | 1,046 | 65.31 ± 0.78 | 64.07 |
| GRU 16 | 2,454 | 64.50 ± 0.72 | 63.59 |
| GRU 32 | 6,438 | 65.67 ± 0.37 | 64.77 |
| Locally adapted SSM | 2,725,078 | 61.26 ± 1.41 | 56.74 |

GRU 32 scored 0.36 percentage points above Conv16 with roughly six times as many parameters. We chose Conv16 (seed 42, epoch 8) and kept the linear classifier to measure how much we could achieve with means and standard deviations alone.

The Conv16 weights occupy 5,856 bytes. After warm-up on a single CPU thread on our machine, the 95th-percentile latency for one person’s window was 0.146 ms for the forward pass and 0.362 ms including track maintenance and resampling. Timing began when Py-Feat produced its readings.

### 1.2 Deep32 as a larger visual feature extractor

We compared 24 configurations with three training seeds each. The selected model, Deep32, takes 1,108 values per time step.

- The low-dimensional branch extends the original 29 values with 52 facial blendshape coefficients and three head angles, for 84 dimensions.
- The high-dimensional branch takes the 1,024-dimensional representation immediately before Py-Feat’s classifier. We project each branch to 32 dimensions, multiply the high-dimensional branch’s projection by 0.5, and add it to the other projection.

Four residual blocks follow, with dilation rates of 1, 2, 4, and 8. Each block applies LayerNorm, a one-dimensional convolution of kernel width 3, SiLU, a linear layer, and dropout, then adds the result to the input. After a final normalization, we concatenate the mean and maximum over the entire window with the mean over the last six steps. A linear layer maps this 96-dimensional representation to six classes. The longest path contains ten projection or convolution layers plus normalization layers.

The first round of experiments focused on predictions at the end of each clip. To evaluate performance during playback, we weighted macro F1 at the halfway point, three-quarter mark, and end of the clip by 25%, 25%, and 50%, respectively. We truncated each track before interpolation so that only frames up to and including the pause point were available. The table reports mean macro F1 (%) over three runs.

| Architecture | Parameters | Training macro F1 | Full-clip validation | Shuffled frames | Weighted validation |
|---|---:|---:|---:|---:|---:|
| Wide convolution on 29 features, regular304 | 107,318 | 81.20 | 68.09 | 65.20 | 66.51 |
| Means and standard deviations of 1,108 features | 13,302 | 82.77 | 66.56 | 66.56 | 65.36 |
| Deep32 | 53,030 | 84.34 | 69.45 | 67.72 | 67.94 |
| Deep52 | 102,810 | 84.99 | 69.35 | 66.34 | 67.60 |
| Deep80 | 194,006 | 86.64 | 69.77 | 66.96 | 68.14 |

Deep80 added 140,976 parameters for a gain of 0.20 percentage points over Deep32 on weighted validation. Under the half-point selection rule, we chose Deep32 (seed 42, epoch 20). The gap between training and full-clip validation was already close to 15 percentage points.

### 1.3 Equal weighting of visual and audio–text predictions for clip sentiment

Giving video, audio, and text one vote each would give a single soundtrack two-thirds of the weight. We trained a joint classifier on audio and its transcript and gave it the same weight as the visual classifier. All branches use regularized logistic regression.

| Branch | Inputs and representation |
|---|---|
| Visual V0 | Seven expression scores and nine action or continuous measurements. For each, we compute the mean, variability, peak, and difference between the means of the last and first thirds, for 64 features. |
| Visual V1 | V0 plus six expression scores, a smile score, three scores for the direction of change, and a corrected smile score. The same four statistics for these 11 signals add 44 features, for 108 in total. |
| Audio A | Silero produces a voice activity reading every 32 ms. We combine these readings with pitch, energy, tone, sound events, and other measurements to obtain 28 features. |
| Text T | SenseVoice transcribes the original soundtrack. We build a TF-IDF vocabulary of 1,822 character unigrams, bigrams, and trigrams on the training set and compute eight additional lexical and syntactic features. |
| Audio–text AT | A joint classifier on the combined A and T features directly estimates the three class probabilities for the clip. |

V1 uses a frozen Deep32 model that we fine-tuned on natural scenes. At each time step, the model combines the 96-dimensional representation with features describing changes in facial actions to predict smile presence and direction of change. We add one quarter of the learned correction to the original smile log odds, then apply the sigmoid function to obtain the corrected score.

With all inputs available, the three class probabilities are

$$
P=0.5P_{V1}+0.5P_{AT}.
$$

We choose the class with the highest probability. If either the audio features or the transcript is missing, the remaining branch (A or T) and V1 receive equal weight. With only a soundtrack, we use AT, A, or T as available. With only video, we use V1. If all three inputs are missing, we leave the result blank.

## 2 Errors in frame voting

### 2.1 Majority voting retains only the top class in each frame

We compared the middle frame, majority voting, and mean scores on the validation set. We chose majority voting as the baseline and kept it for cross-corpus testing. Each frame contributes only its highest-scoring class, losing both the margin between scores and the sequence of movements.

At **04:02.633** in one recording, the person on screen tilts their head and rests a finger against their temple. The nearest frame scores 42.1% neutral and 32.1% sad. Using the preceding four seconds, Conv16 scores the expression as 51.2% sad and 27.1% neutral. Against the silent-viewing votes on CREMA-D, the voting baseline classified 42/119 sad clips as neutral and 8/309 neutral clips as sad.

### 2.2 Frame voting missed most negative utterances

We reconstructed the baseline from saved frame features. For each frame, we mapped the highest-scoring expression to sentiment. Happiness counted as positive, anger, disgust, fear, and sadness as negative, and neutral and surprise as neutral. Ties at the clip level went to neutral. Conv16 voting used the same mapping and fell back to single-frame predictions when fewer than eight observations were available.

Frame voting correctly classified 274 of 715 Chinese clips. Recall was 91.15% for neutral, 36.43% for positive, and just 22.38% for negative sentiment (77/344). We also examined 44 clips with a clear discrepancy between visual and overall sentiment. Annotators rated the silent video as positive but the full clip, including the voice and words, as neutral or negative.

### 2.3 Evaluating expression classification and smile localization

Two frames can show the same degree of lip corner elevation even as the corners rise in one and fall in the other. We evaluated smile type, direction of change over half a second, and the onset and offset of each event separately.

| Task | Reference labels | Prediction unit | Main metrics |
|---|---|---|---|
| Basic expressions | Silent-viewing votes or the actor’s intended expression | Current window of a continuous face track | Six-class macro F1 and per-class confusion counts |
| Smile dynamics | Manual intensity, boundary, and speaker-role annotations | A time point or a complete event | Direction macro F1, weak-smile recall, short-smile hits, false alarms per minute |
| Clip sentiment | Overall rating after watching and listening to the full clip | One video clip | Macro F1 and per-class recall for negative, neutral, and positive sentiment |

## 3 Training and optimization

### 3.1 Training expression models on viewer vote distributions

Each CREMA-D clip received 6 to 12 votes from viewers watching without sound. Ten votes for sadness and one for fear reflect much closer agreement than five votes for neutral, four for sadness, and one for fear. We gave the full vote distribution 60% of the weight and the distribution over the winning classes 40%.

Let $p_c$ be the share of votes for class $c$ and $m_c$ its share of the winner’s weight. A sole winner receives 1, and tied winners split that weight equally. Let $f_c$ be the training-set mean of $m_c$, $\bar f$ the mean of $f_c$ across the six classes, and $q_c$ the model’s predicted probability. The training target and per-clip loss are

$$
y_c=0.6p_c+0.4m_c,\qquad
\mathcal L=-\sum_{c=1}^{6}\sqrt{\frac{\bar f}{f_c}}\,y_c\log q_c.
$$

The second example yields targets of 0.70 for neutral, 0.24 for sadness, and 0.06 for fear. We kept ties in training and weighted minority classes by the inverse square root of their frequency.

Conv16 standardizes inputs using training-set means and standard deviations, floors each standard deviation at 0.03, and clips standardized values to ±6. Both models use AdamW and the loss above, with a gradient norm limit of 1. After each epoch, we checked validation macro F1 for Conv16 and the weighted validation score for Deep32.

| Model | Learning rate | Weight decay | Batch size | Maximum epochs | Early stopping patience | Random seeds |
|---|---:|---:|---:|---:|---:|---|
| Conv16 | 0.003 | 0.02 | 128 | 60 | 8 epochs | 42, 73, 101 |
| Deep32 | 0.0006 | 0.04 | 192 | 45 | 7 epochs | Three seeds, selected 42 |

For the SSM comparison, we used the [authors’ code](https://github.com/MSA-LMC/SSM/tree/fcc547ba5f2793d9d545c1685eee6691648b115e) and a frozen [ViT-B/16](https://huggingface.co/timm/vit_base_patch16_clip_224.openai). The authors’ fine-tuned weights were unavailable to us at the time, so we trained the temporal layers and task heads locally. The primary task used viewer votes to supervise expression classification. An auxiliary task distilled Py-Feat’s AU scores with a loss coefficient of 0.35.

### 3.2 Training separate models for smile type and direction of change

**Smile type.** On CDFED, we used L2-regularized logistic regression to test how well different facial actions distinguished a bitter smile from happiness. On SFU, we distinguished positive from nervous smiles. We expanded Conv16’s final layer from 32 → 6 to 32 → 8, normalizing the six original classes and the two new classes separately. This raised the parameter count from 1,046 to 1,112.

Each fold started from the same Conv16 weights and ran for eight epochs. We first froze the convolutions and trained only the two new rows. We then froze the original six rows, unfroze the convolutions, and added 5,151 windows from the original training set to train jointly on the six expressions and smile type.

**Direction of change.** On IFADV, we retained Deep32’s six expression outputs and added two tasks: detecting a smile and estimating its direction of change. We compared the annotated smile intensity at each time point with its value 500 ms earlier to label it as increasing, steady, or decreasing. Adding only the output layers brought the model to 53,418 parameters. Adding differences between the mean low-dimensional readings in two intervals brought it to 57,898. To distinguish movements of equal amplitude completed in half a second or two seconds, we also tried dividing the mean difference by the actual elapsed time.

### 3.3 Including short-smile hits in model selection

The workbench records a confirmation time once the score has met the threshold continuously for at least 80 ms. For a short smile to count as a hit, its detected onset must fall within 500 ms of the annotated onset and the detected and annotated intervals must overlap. Each detection can match only once.

The first development set contained just 8 short smiles, so we left the hit count out of model selection. The selected model detected 2, compared with 4 for the original method. On the held-out set, false alarms per minute fell from 6.64 to 5.61, but hits on the 18 short smiles fell from 16 to 7.

In the second round we included short-smile hits in model selection. We froze Deep32 after training on natural scenes and trained separate branches for smile state and direction. We paired smiling and nonsmiling windows from the same person speaking with a similar degree of mouth opening. We also tested weighting by event and using the preceding 24 seconds as a personal baseline. The final follow-up evaluation used just one quarter of the smile-state correction.

### 3.4 Selecting visual features and comparing three fusion strategies

V1 narrowly outscored V0 on development macro F1 (52.34% versus 52.28%), so we selected V1. We trained A, T, and AT separately, selecting regularization strength and class weights on the development set. We compared two weighting strategies against a baseline that gave V1 and AT equal weight.

**Continuous gating.** We grouped the 530 training clips by source and split them into five folds. For each held-out fold, we rebuilt the vocabulary, normalization parameters, and four branch classifiers on the other four folds, then predicted the held-out clips. This exposed the gate to the errors each branch made on new sources.

There were 257 clips with complete inputs and different top predictions from the two branches. We trained an L2-regularized logistic gate on 14 features to minimize the log loss of the mixed probabilities. We tripled the weight of examples where the model detected a smile but annotators rated the full clip as neutral or negative. With $z$ denoting the gate’s linear output and $\sigma$ the sigmoid function, the audio–text weight $w$ and clip probabilities are

$$
w=0.5+0.36\,[2\sigma(z)-1],\qquad P=(1-w)P_{V1}+wP_{AT}.
$$

The gate adjusted the weights only when the visual branch favored positive sentiment and AT favored neutral or negative sentiment. During development, we added a rule for sustained smiles with a negative AT prediction and all four auxiliary signals available. We found the AT weight at which the prediction would cease to be positive and set the lower bound 0.04 above that value. We capped the final weight at 0.90.

**By tone.** The AT weight rises to 72% when all three inputs are available, the branches disagree on the top class, AT favors negative sentiment, and angry or sad tone covers more than 15% of the audio in total. All other clips retain equal weights or follow the missing-input rules in Section 1.3. We originally included this rule as a control. After it beat equal weighting on the 715 clips and another 216 clips, we registered a separate follow-up evaluation, froze the rule, and scored 181 previously unscored clips.

<a id="results"></a>

## 4 Results and baseline comparisons

### 4.1 Conv16 correctly classified 76 and 136 more clips on two acted datasets

The table reports six-class macro F1 (%). Visual votes come from viewers who watched without sound. Script labels specify the expression the actor was asked to portray.

| Method | CREMA-D visual votes, 1,073 clips | CREMA-D script, 1,147 clips | RAVDESS script, 1,055 clips |
|---|---:|---:|---:|
| Py-Feat, middle frame | 52.30 | 43.54 | 57.60 |
| Py-Feat, frame majority vote | 56.71 | 45.98 | 61.57 |
| Py-Feat, mean scores | 55.64 | 45.03 | 63.15 |
| Linear classifier on summary statistics | 65.03 | 57.59 | **74.77** |
| Conv16 | **65.97** | **57.69** | 74.23 |
| Locally adapted SSM | 56.76 | 51.80 | 59.99 |

We compared Conv16 with majority voting in 5,000 paired bootstrap samples drawn by actor. With CREMA-D visual votes, Conv16 gained **9.27 percentage points** (95% interval +6.02 to +13.50). Scores improved for all 14 actors. On RAVDESS, the gain was **12.67 percentage points** (interval +8.80 to +16.77), with improvements for 21 of 24 actors. In a five-fold check grouped by actor within the original training set, Conv16 beat voting in every fold.

**Statistics across frames accounted for most of the gain.** A linear classifier trained on viewer votes using only means and standard deviations came within one percentage point of Conv16 on both datasets. Shuffling the frames reduced Conv16’s validation macro F1 from 65.31% to 64.07%.

Conv16 performed better on sadness, while the linear classifier performed better on anger.

| Class F1 | CREMA-D linear | CREMA-D Conv16 | RAVDESS linear | RAVDESS Conv16 |
|---|---:|---:|---:|---:|
| Sadness | 43.72% | **50.89%** | 54.70% | **61.05%** |
| Anger | **65.62%** | 63.77% | **81.92%** | 72.61% |

Among the 119 sad clips, switching to Conv16 reduced the number classified as neutral from 42 to 14. Of the original 42 errors, Conv16 corrected 15 to sadness, kept 11 as neutral, and assigned 10 to fear, 5 to disgust, and 1 to happiness. Errors in the opposite direction increased. Of 309 neutral clips, the number classified as sad rose from 8 to 22.

### 4.2 Deep32 led on acted clips but trailed by 15.53 percentage points on film and TV clips

| Evaluation | Conv16 macro F1 (%) | Deep32 macro F1 (%) | Difference (percentage points) |
|---|---:|---:|---:|
| CREMA-D, full clips, six classes | 65.97 | 70.78 | +4.80 |
| RAVDESS, full clips, six classes | 74.23 | 78.86 | +4.62 |
| CREMA-D, continuous playback, equal weight per clip | 61.37 | 65.53 | +4.16 |
| RAVDESS, continuous playback, equal weight per clip | 69.94 | 75.17 | +5.23 |
| NFED, full film and TV clips, three classes | 78.01 | 62.48 | −15.53 |

Continuous playback covered 53,479 valid windows, with each clip contributing the same total weight. On both acted datasets, Deep32 led from the first valid window. Among 145 angry CREMA-D clips, the number labeled neutral fell from 30 to 7. Among 309 neutral clips, the number labeled angry rose from 9 to 24.

Neutral clips accounted for most of the loss on film and TV footage. On the first external NFED test, Conv16 correctly classified 255 of 408 neutral clips, compared with just 91 for Deep32. The number mislabeled negative rose from 148 to 306. NFED differs from the acted datasets in filming style, participants, and labels. Given these errors, the workbench retains Conv16 and makes the seven single-frame scores available for comparison.

### 4.3 Equal weighting beat frame voting by 154 correct clips and the visual model by 52

We evaluated all six methods on the same 715 Chinese clips. Macro F1 and class recalls are percentages.

| Method | Macro F1 | Negative recall | Neutral recall | Positive recall | Correct clips |
|---|---:|---:|---:|---:|---:|
| Py-Feat voting | 39.70 | 22.38 | 91.15 | 36.43 | 274 |
| Conv16 voting | 48.30 | 51.16 | 80.53 | 32.95 | 352 |
| Visual V1 | 51.09 | 42.44 | 60.18 | 62.79 | 376 |
| **Equal visual and audio–text weights** | **57.06** | **59.01** | **55.75** | **62.79** | **428** |
| Continuous gating | 56.90 | 63.37 | 56.64 | 56.59 | 428 |
| By tone | 57.85 | 64.53 | 53.98 | 59.69 | 437 |

**From frame voting to equal weighting.** The visual model and audio–text inputs together gained 17.36 percentage points. Correct negative predictions rose from 77/344 to 203/344. Correct neutral predictions fell from 103/113 to 63/113.

**Holding the visual model fixed.** Adding AT to V1 raised macro F1 by **5.97 percentage points**. Using 10,000 paired bootstrap samples across 28 sources, the 95% interval was +3.95 to +7.97 percentage points. Leaving out one source at a time produced gains ranging from 5.56 to 6.57 percentage points.

| Reference class | Correct with visual V1 | Correct after adding AT | Net change |
|---|---:|---:|---:|
| Negative | 146 | 203 | +57 |
| Neutral | 68 | 63 | −5 |
| Positive | 162 | 162 | 0 |

Adding AT corrected 78 errors, introduced 26, changed 26 wrong predictions to other wrong predictions, and left 585 unchanged. Most of the corrections recovered negative utterances that the visual classifier missed.

Audio alone, transcripts alone, and the joint audio–text classifier scored 41.89%, 39.80%, and 46.20% macro F1, respectively. Assigning one third of the weight each to V1, A, and T yielded a macro F1 of 56.56%.

In the visual-only comparison, V0 narrowly trailed V1 on the development set. On the test set, V0 scored 52.38% macro F1 compared with 51.09% for V1.

### 4.4 Tone-based weighting improved recall for negative sentiment

Continuous gating raised development macro F1 from 54.73% to 55.18%. On the 715 previously evaluated clips, the gate adjusted weights 167 times and changed 33 predictions. It corrected 16 errors, introduced 16, and changed one wrong prediction to another. The total number correct stayed the same, while macro F1 fell from 57.06% to 56.90%. Raising the AT weight to 72% on every disagreement would have lowered macro F1 further to 53.97%.

By tone correctly classified 19 more negative clips, 2 fewer neutral clips, and 8 fewer positive clips.

| Chinese evaluation set | Equal, macro F1 | By tone | Difference (percentage points) | Paired 95% interval by source |
|---|---:|---:|---:|---:|
| Original test set, now used for regression testing, 715 clips | 57.06 | 57.85 | +0.79 | [−0.40, +1.82] |
| New clips from development sources, 216 clips | 55.95 | 56.50 | +0.55 | [−1.14, +2.31] |
| Follow-up on recurring appearances in development sources, 181 clips | 55.56 | 57.26 | +1.70 | [−0.87, +5.59] |

Errors within a production may be correlated. Across 10,000 paired bootstrap samples grouped by source, the 95% intervals for all three differences included zero. The workbench uses equal weights by default and offers **By tone** as an option.

### 4.5 Cases where visual and overall sentiment diverge

**Clips with a discrepancy in the human ratings.** Equal weighting and By tone each classified **22/44 clips** correctly on the original test set and **34/79 clips** across all three sets. These annotations describe visual and overall sentiment. Distinguishing an angry laugh from a bitter smile requires separate annotations of smile type.

**Clips selected by detected smiles.** We required a smile score of at least 0.70 at two or more consecutive samples on the same track, no more than 260 ms apart. Of the 1,112 clips across the three sets, 356 met this criterion.

| Measure | Equal | By tone | Change |
|---|---:|---:|---|
| False positives among 116 smiling clips with nonpositive sentiment | 59 | 48 | 11 fewer false positives |
| True positives among 240 smiling clips with positive sentiment | 204 | 196 | 8 fewer hits |
| Correct three-class predictions across all 356 clips | 251 | 253 | Net gain of 2 |

Of the 11 cases that ceased to be false positives, 10 changed to the correct class. The remaining clip changed from positive to negative even though its reference label was neutral.

**Sarcasm in English.** On 135 target utterances from MUStARD++, equal weighting, continuous gating, and By tone each classified 104 as positive. In 94 clips we had no usable primary face track. In 37 of the remaining 41, the AT branch itself favored positive sentiment. Even among the 14 clips with complete inputs and a sustained smile, 13 were classified as positive.

Of the 714 Chinese test clips with speech, 668 had an unambiguous tone label. Only 119 of the 2,504 MELD clips with audio had one. The match rate for character bigrams in the Chinese training vocabulary fell from 28.39% to 0.42%. The tone rule never fired on MELD.

A follow-up experiment could hold the annotated conversations and target utterances fixed, then add preceding context, speaker identity, and smile onset one at a time. Each step would record how many additional negative clips were identified and how many positive hits were lost.

### 4.6 Smile type and movement localization

**Smile type.** On CDFED, macro F1 for distinguishing bitter smiles from happiness improved as we added features. Lip corner pull alone (AU12) yielded 56.2%. Adding cheek raise (AU6) raised the score to 71.1%, and using all 17 AUs shared by the two classes raised it to 77.3%. Adding ordinary smiles as a third class lowered macro F1 to 64.7%.

Of 256 spontaneous smile clips from SFU, the original model classified 42 nervous smiles and 190 positive smiles as happy. The table compares methods on just these 232 clips.

| Method | Nervous smiles recovered | Positive smiles mislabeled nervous |
|---|---:|---:|
| Calibrate the original happiness score only | 18 / 42 | 22 / 190 |
| Joint fine-tuning with shared convolutional layers | 23 / 42 | 41 / 190 |

Joint fine-tuning recovered 5 more nervous smiles and mislabeled 19 more positive smiles. Across all 256 clips, mean recall over the two classes was 0.29 percentage points lower than with calibration alone. The workbench retains the original six outputs.

**Direction of change.** On IFADV we calculated macro F1 over increasing, steady, and decreasing smile intensity for each person, then averaged across people.

| Method | Direction macro F1 (%) |
|---|---:|
| Original 96-dimensional Deep32 representation | 34.37 |
| Joint training with shared outputs | 29.95 |
| Add changes computed on a fixed time scale | 43.79 |
| Add changes computed using actual elapsed time | 47.64 |

The first two rows also differ in their training tasks. Only the time scale changed between the last two rows. Using actual elapsed time raised direction macro F1 by 3.85 percentage points but lowered macro F1 for smile presence from 71.53% to 66.77%.

**Localizing short smiles.** In the second evaluation, recall for weak smiles during speech, averaged across people, fell from 73.43% to 73.08%. Both methods detected the same 10 of 14 short smiles. Frame-by-frame inspection of the other 4 showed that all 3 brief, weak smiles during speech had crossed the threshold.

| Reason for the miss | Count | Frame-by-frame observations |
|---|---:|---|
| Confirmation outside the tolerance window | 2 | The scores crossed the threshold 390 and 410 ms after onset. The next frames confirmed the detections at 510 and 530 ms, exceeding the tolerance by 10 and 30 ms, respectively. |
| Two smiles merged into one | 1 | A detection ran from 4.89 s before the annotated onset to 7.23 s after it, missing the pause and the second onset. |
| Score stayed below the threshold | 1 | Both models missed the event. |

To address confirmation delays and merged events, we subsequently trained separate outputs for smile state, onset, and offset. See the [smile boundary detection experiment](question-answer-matching-and-reaction-localization-in-conversations.md#smile-boundaries).

<a id="datasets"></a>

## 5 Data sources and protocols

We conducted these experiments during development of EmotionScope 0.1.7. We split data by actor, original conversation, or source before extracting time windows so that overlapping windows stayed together. We selected models and thresholds on the development sets. Once we had used test material to investigate errors, we treated it as regression data in later runs. For paired resampling we drew whole people or sources and scored both methods on the same samples.

### 5.1 Training and external evaluation of basic expressions

| Source | Samples and use |
|---|---|
| [CREMA-D](https://github.com/CheyneyComputerScience/CREMA-D) | We split 7,442 clips by actor with seed 42. Training included 63 actors and 5,153 clips, validation 14 actors and 1,142 clips, and testing 14 actors and 1,147 clips. Two training clips and one validation clip lacked enough continuous readings. We trained on silent-viewing votes. We counted the 74 test clips with tied top votes separately and used the remaining 1,073 for the main evaluation. We used all 1,147 for the comparison against the actors’ intended expressions. |
| [RAVDESS](https://zenodo.org/records/1188976) | We scored this external test against the actors’ intended expressions. We kept only speaking clips in the six shared classes of anger, disgust, fear, happiness, neutral, and sadness. Removing one exact duplicate by file hash left 24 actors and 1,055 clips. This dataset played no part in model selection. |
| [NFED](https://doi.org/10.18112/openneuro.ds005047.v1.0.7) | Of 1,320 clips from film and television, 1,208 had enough continuous readings. We scored against the authors’ three classes, mapping happiness to positive, keeping neutral, and mapping the other four classes to negative. Section 4.2 reports the first external test. Later screening flagged a possible match with a training actor. We excluded that record from subsequent regression tests for both methods, leaving 1,207 clips. |

### 5.2 Multimodal fusion and cross-language evaluation

For [CH-SIMS v2(s)](https://arxiv.org/abs/2209.02604), overall ratings below, equal to, and above zero correspond to negative, neutral, and positive sentiment. We used the separate human visual ratings only to examine discrepancies after scoring. The model used automatic transcripts of the original soundtrack.

| Split | Source groups | Clips | Use |
|---|---:|---:|---|
| Training | 22 | 530 | Fit normalization parameters, character vocabulary, and classifiers |
| Development A | 12 | 351 | Validate on entirely held-out sources |
| Development B | 14 | 231 | Average macro F1 equally with A for model selection |
| Test | 28 | 715 | 344 negative, 113 neutral, 258 positive |

Hashes of the original videos, primary face track files, and valid speech in 16 kHz mono PCM revealed no exact duplicates across splits. Grouping by source kept neighboring clips from the same series together, though actors could still appear in different productions. The additional sets of 216 and 181 clips came from 26 and 19 development sources, respectively. Some people in the last set may have appeared in earlier sets.

We used [MUStARD++](https://aclanthology.org/2022.lrec-1.756/) to test sarcasm in English. The model received only the target utterance on video with its original audio, without preceding context. All 135 clips had happiness as the surface emotion and annoyance, frustration, sadness, disgust, or ridicule as the implied emotion. We used [MELD](https://github.com/declare-lab/MELD) to check English tone labels, vocabulary coverage, and how often the weighting rule fired.

### 5.3 Annotations for smile type, direction, and boundaries

- [Zhejiang University CDFED](https://zju-eclab.github.io/resources/cdfed/) includes bitter smiles, happiness, and ordinary smiles from each of 64 performers. We used eight-fold cross-validation grouped by person. The authors’ table records which AUs appeared without preserving their temporal order.
- After filtering the [SFU spontaneous smile clips](https://github.com/Justin-Heer/Nervous-Smile-Detection), we retained 200 positive smiles and 56 nervous smiles from 26 source videos. Each fold held out an entire source video. Nervous smiles include smiles during embarrassment or discomfort. CDFED performers produced bitter smiles on request.
- For the first round on [IFADV Dutch dyadic conversations](https://www.fon.hum.uva.nl/IFA-SpokenLanguageCorpora/IFADVcorpus/), we used 8 conversations with 12 people. We grouped people who appeared together, assigning 5 to training, 2 to validation, and 5 to testing. The second short-smile evaluation covered previously unscored intervals for 14 people across 15 video streams, totaling 42 minutes 47 seconds and 135 complete events. Within this round we separated training, development, and held-out sets by person, conversation, and recording. Earlier evaluations had used other intervals featuring people in this held-out set.

Using the [extended IFADV annotations](https://zenodo.org/records/14759144), we merged smiles and laughter separated by at most 200 ms. A short smile lasted less than one second, with both boundaries inside the clip. We counted a time point as a weak smile during speech when the person was speaking and the annotated intensity was *subtle* or *low*. A short smile qualified as a weak smile during speech if both conditions held for at least half its duration.

### 5.4 Code and result verification

The [evaluation counts](evaluation.json) and [recalculation instructions](evaluation.md#复算首页数字) let readers verify the main classification scores and hit counts.

| Component | Repository files |
|---|---|
| Face windows, normalization, and Conv16 inference | [temporal.py](../engine/src/emotionscope/vision/temporal.py) and [Conv16 weights](../engine/src/emotionscope/vision/conv16.safetensors) |
| Deep32 and smile dynamics | [dynamics.py](../engine/src/emotionscope/vision/dynamics.py) and [visual branch weights](../engine/src/emotionscope/vision/deep32_v1.safetensors) |
| Visual and audio–text classification, conditional weighting | [valence.py](../engine/src/emotionscope/analysis/valence.py) |
| Segment comparison and tests | [contrast.py](../engine/src/emotionscope/analysis/contrast.py) and [test_segment_contrast.py](../engine/tests/test_segment_contrast.py) |
