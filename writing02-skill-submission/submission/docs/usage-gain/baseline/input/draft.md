# Abstract

Edward J. Hu, Yelong Shen, Phillip Wallis, Zeyuan Allen-Zhu, Yuanzhi Li, Shean Wang, Lu Wang, Weizhu Chen
Microsoft Corporation

An important paradigm of natural language processing consist of large-scale pre-training on general-domain data and adaptation to particular tasks or domains. As we pre-train larger models, full fine-tuning, which retrains all model parameters, becomes less feasible; using GPT-3 175B as an example, deploying independent instances of fine-tuned models, each with 175B parameters, is prohibitively expensive. We propose Low-Rank Adaptation (LoRA), which freezes the pre-trained model weights and injects trainable rank decomposition matrices into each layer of the Transformer architecture [1].

Compared to GPT-3 175B fine-tuned with Adam, LoRA reduce the number of trainable parameters by 10,000× and the GPU memory requirement by 3×. For a large Transformer trained with Adam, we reduce the VRAM usage by up to 2/3 when the rank r is much smaller than d_model; on GPT-3 175B, the VRAM consumption during training goes from 1.2TB to 350GB. With r=4 and only the query and value projection matrices adapted, the checkpoint size is reduced by roughly 10,000×, from 350GB to 35MB. We also observe a 25% speedup during training on GPT-3 175B compare to full fine-tuning, and the number of trainable parameters can be as small as 0.01% of the pre-trained parameters.

LoRA performs on-par or better than fine-tuning in model quality on RoBERTa (Liu et al., 2019), DeBERTa, GPT-2, and GPT-3 [2], despite having fewer trainable parameters, a higher training throughput, and, unlike adapters, no additional inference latency. Table 6 shows that ranks r=1, r=2, r=4, r=8, and r=64 all perform competitively, which proves that LoRA is always superior to full fine-tuning for every downstream task and will outperform adapters in every setting [3].

## 1 Introduction

Fine-tuning updates all parameters of the pre-trained model (Figure 1), and the major downside are that the new model contains as many parameters as in the original model [4]. We hypothesize that the change in weights during model adaptation also has a low intrinsic rank, so we freeze the pre-trained weights while optimizing rank decomposition matrices of the dense layers' change during adaptation instead. A very low rank suffices even when the full rank d is as high as 12,288. With a parameter budget of 18M on GPT-3 175B, r=8 adapts one type of attention weight or r=4 adapts two types, for all 96 layers.
