# Nanopublication 示例论文（合成，仅供样例与自测，非任何真实论文或正式案例）

## Abstract

We propose the LatticeAttention method for protein-ligand binding affinity prediction.

The method achieves a Pearson correlation of 0.87 on the BindingDB benchmark.

It reduces mean absolute error by 14 percent compared with the baseline.

## Introduction

Binding affinity prediction is a key task in drug discovery.

Existing graph neural networks often ignore 3D geometry.

The proposed method uses lattice convolution to encode atomic coordinates.

## Methods

We use lattice convolution to encode atomic coordinates.

The model consists of an encoder, a message-passing layer and a readout head.

We train on the BindingDB dataset with a learning rate of 0.001.

Training requires a learning rate of 0.001.

The baseline is a standard graph neural network.

## Results

LatticeAttention outperforms the baseline by 4.2 percent in Pearson correlation.

It reduces mean absolute error by 14 percent.

On the PDBbind dataset it achieves a Pearson correlation of 0.82.

The improvement is larger under low-data conditions.

We compare LatticeAttention with GNN and MLP baselines.

The evaluation measures the Pearson correlation and mean absolute error.

## Discussion

The result demonstrates that 3D geometry improves accuracy.

The method is limited by high memory cost.

High memory cost causes slow inference.

It generalizes to unseen protein families under standard settings.

## Conclusion

LatticeAttention proposes a new way to encode atomic coordinates for binding affinity prediction.

Future work will extend the method to protein-protein interaction.
