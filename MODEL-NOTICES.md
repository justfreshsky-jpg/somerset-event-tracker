# Public-text translation models

Model weights are downloaded unmodified from the publishers during a bounded cloud
build. They are not bundled into the website. Only public event titles and notes
are inputs. Reviewed phrases and original text remain available when inference fails.

| Role | Publisher/model | Pinned revision | Published license |
| --- | --- | --- | --- |
| Primary, Turkish/Arabic/Urdu | [Meta M2M100 418M](https://huggingface.co/facebook/m2m100_418M) | `55c2e61bbf05dfb8d7abccdc3fae6fc8512fd636` | [MIT](https://huggingface.co/facebook/m2m100_418M/blob/main/LICENSE) |
| Turkish fallback | [Helsinki-NLP OPUS-MT tc-big English–Turkish](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-en-tr) | `e539fc16a8a1a0ea5950eb339b595bfcce990e90` | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Arabic fallback | [Helsinki-NLP OPUS-MT English–Arabic](https://huggingface.co/Helsinki-NLP/opus-mt-en-ar) | `03087980e8ce753d64b3248ed0a912444545b840` | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) |

OPUS-MT was developed by Jörg Tiedemann, Santhosh Thottingal and the OPUS-MT
contributors. See [OPUS-MT: Building open translation services for the World](https://aclanthology.org/2020.eamt-1.61/)
and each model card for training data and evaluation details. We use the published
weights without modification; our application adds validation, caching and fallback.
No endorsement by the model authors is implied.

A December 2, 2026 four-phrase CPU smoke check rejected the candidate Helsinki-NLP
English–Urdu model and Qwen3-0.6B for Urdu because their outputs changed meaning or
repeated text. Neither is enabled. National origin was not a selection criterion;
task quality, access, license and bounded runtime were. Larger models and hosted
services have not been benchmarked or configured.

All enabled models use the same download host and CPU runtime. Fallback helps with
model-specific failures; it does not remove that shared dependency. Cached reviewed
translations and the original text are the final availability fallback. Free hosted
API tiers are not unlimited production capacity and would require separate verified
access and quotas before adoption.
