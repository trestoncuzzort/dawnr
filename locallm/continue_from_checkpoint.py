"""Continue training an existing locallm checkpoint on a new corpus.

`train.py` builds a model and a tokenizer from scratch, which is why every
locallm row on the project's scoreboard is a small model that saw only the
pipeline's own tiny corpus. This script is the missing path: take a core that
was pretrained on real source, keep its frozen tokenizer and weights, and
specialize it on the filtered t data.

Identities are recorded before the first update, the training state resumes
exactly, and the export is an ordinary project checkpoint that
`checkpoint.load_checkpoint` and `t/loop_locallm.py generate` already read.

Since the r12 build (schema 2):

* The validation holdout is chosen by `--split-seed` and, by default, by a
  hash of each document's own text (`--split-by hash`), so it does not move
  with `--seed` or with the rest of the corpus. Dodge et al. (arXiv:2002.06305)
  separate the seeds that set initialization and data order; the holdout is a
  third one here. `--split-by order --split-seed <old --seed>` reproduces a run
  from before this change.
* `--deterministic` asks PyTorch for deterministic kernels before any CUDA use
  (docs.pytorch.org/docs/2.14/notes/randomness.html); run.json records what was
  requested and what the process actually got, either way.
* `--doc-batches` trains on one whole document per row (data.DocumentBatches)
  instead of random windows; `--keep-every N` writes weights-only copies of the
  model every N steps for a later stopping-step choice on a dev split (LIMA,
  arXiv:2305.11206, picks its epoch on a dev set rather than by perplexity).
* `--replay-data <source train.txt> --replay-frac F` draws F of every batch's
  rows from the source corpus the core was pretrained on, as random block-size
  windows exactly as pretraining drew them, on the windows path and under
  `--doc-batches` alike (Ibrahim et al., arXiv:2403.08763: 5% replay for a
  weak distribution shift, 25% for a strong one; MiniCPM, arXiv:2404.06395,
  Table 1: fine-tune data mixed into the decay phase took MBPP 24.4 -> 30.3).
  `--source-validation <validation.txt>` (the file beside --replay-data by
  default) has the source corpus's loss measured on fixed windows before and
  after the fine-tune and written to run.json as `source_losses`, so a run
  with no replay measures what it forgot.
* `--pairs FILE --pref-loss dpop` adds a preference term against the recited
  attractors (t/negatives_from_spec_disagreements.py) to the language-model
  loss: DPO-Positive, Smaug Eq. 3 (arXiv:2402.13228), which keeps a hinge on
  the chosen side's log-probability inside the DPO log-sigmoid so the
  preferred program cannot be pushed below its value under the reference. The
  reference is a frozen copy of --init, scored once at the start. Plain DPO is
  not offered: on pairs that share most tokens it lowers the preferred
  completion (Smaug: -1.82 against -0.26 under DPOP for the tokens after the
  edit; Iterative RPO, arXiv:2404.19733: 61.8 against 73.1 without and with a
  likelihood term; this project's round 2 on twins: reward accuracy 1.0 and
  tests passing 5 to 3). With `--pref-loss none` the pairs are gated and
  recorded and the run is bit-identical to one without them. The pair pass
  runs without dropout, as the reference was scored (pair_forward; TRL's
  DPOTrainer disables dropout in both models by default), and every pair's
  chosen side must be a document of --data, head and program byte for byte
  (load_pairs), or the run refuses by line.
* `--fim-rate R` re-cuts R of the training documents every epoch into
  fill-in-the-middle form (fim.py; Bavarian et al., arXiv:2207.14255), per
  document under `--doc-batches` and as a re-transformed stream on the
  windows path. Validation and the reported train loss stay left to right. An
  --init whose tokenizer has no FIM sentinels gets them appended, each new
  embedding row set to the mean of the existing rows (Hewitt, "Initializing
  New Word Embeddings for Pretrained Language Models": small random rows can
  take the softmax over when the trained logits are large and negative); the
  extended tokenizer is what the run writes beside its checkpoints.
"""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / "t"
sys.path.insert(0, str(T))
sys.path.insert(1, str(Path(__file__).resolve().parent))

import loop_filter

# 1: the holdout followed --seed's document order. 2: --split-seed, a hash of
# each document by default, determinism and batching recorded.
SCHEMA = 2
CUBLAS_WORKSPACE = ":4096:8"
RESUME_KEYS = ("init_ckpt_sha256", "corpus_sha256", "evaluation_split_sha256", "seed", "split_seed",
               "batch_size", "block_size", "lr", "warmup", "dropout", "grad_clip", "eval_iters")
RESUME_PATHS = (("split", "by"), ("split", "val_frac"), ("split", "train_sha256"), ("split", "val_sha256"),
                ("batches", "kind"), ("reproducibility", "requested"),
                ("replay", "sha256"), ("replay", "frac"), ("source_validation", "sha256"),
                ("pairs", "sha256"), ("pairs", "loss"), ("pairs", "beta"), ("pairs", "lambda"),
                ("pairs", "batch_size"), ("fim", "rate"), ("fim", "spm_rate"), ("fim", "span"))
# recorded from 2026-12-16 on: a state.pt written before has no value to compare, and is not resumed
RESUME_KEYS_SINCE_2026_12_16 = ("grad_clip", "eval_iters")
PREF_LOSSES = ("none", "dpop")


def check_resume(saved: dict, current: dict) -> None:
    """Refuse a resume whose run would not be the run that was started.

    A resume used to compare the inputs and seeds only, so --val-frac could change between two halves of one run:
    shrinking it moved held-out documents into training (6 of 11 in the locallm review of 2026-12-16, finding T-1),
    and the validation loss before and after was taken on different sets. The split itself (its fraction and both
    sides' hashes), and every setting that shapes the steps (batch and block size, learning rate, warmup, dropout,
    gradient clipping, and the evaluation draws, whose window count decides which windows are scored) are bound
    now, as the separate locallm repository bound train_factorial's in 2f6e8f5. --steps is not: a run is continued
    past its end by raising it (test_resume_continues_the_same_run), and --keep-every only names which steps are kept.
    """
    for key in RESUME_KEYS_SINCE_2026_12_16:
        if key not in saved:
            raise ValueError(f"cannot resume: state.pt does not record {key} (it was written before 2026-12-16), so "
                             f"whether it changed cannot be told; start the run again")
    for key in RESUME_KEYS:
        if saved.get(key) != current[key]:
            raise ValueError(f"cannot resume: {key} changed since this run started")
    for path in RESUME_PATHS:
        if nested(saved, path) != nested(current, path):
            raise ValueError(f"cannot resume: {'.'.join(path)} changed since this run started")
    if not decay_matches(saved, current):
        raise ValueError("cannot resume: weight decay changed since this run started")


def train_side_pairs(rows: list[dict], val_docs: list[str]) -> tuple[list[dict], list[int]]:
    """(the pairs whose document is on the training side of this run's split, the task ids of those left out).

    load_pairs makes each pair's head + chosen program a document of --data, and the corpus is then split; nothing
    looked at which side a pair's document landed on, so a pair from a validation document was trained on by the
    pair pass while the language-model pass held it out (3 of 3 such pairs in the locallm review of 2026-12-16,
    finding T-2; about one pair in ten on real data, the holdout's share). The split is this run's own (--val-frac,
    --split-seed), so a pairs file cannot know it: the trainer leaves those pairs out, as it leaves the validation
    documents out of the language-model pass, and records them. A pair whose document also appears inside a
    validation document is left out too: held out is the side to err on."""
    held = "\x00".join(val_docs)
    kept, left_out = [], []
    for row in rows:
        if (row["prompt"] + row["chosen"].strip("\r\n")) in held:
            left_out.append(row["task_id"])
        else:
            kept.append(row)
    return kept, left_out


def file_sha256(path):
    value = sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def text_sha256(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def init_paths(init) -> tuple[Path, Path]:
    """The checkpoint file and the tokenizer behind `--init` (2026-09-29): a
    run directory (its ckpt.pt, the full training state) or a weights-only
    checkpoint file with the tokenizer beside it (a pretraining run's best.pt,
    a kept ckpt-step-N.pt), the reading checkpoint.load_checkpoint already
    gives a generation path. PyTorch's own guide keeps the two shapes apart
    (docs.pytorch.org/tutorials/beginner/saving_loading_models.html: a model
    state_dict for inference or warm-starting, a general checkpoint with the
    optimizer for resuming); both initialize a continuation here, since only
    "model" and "config" are read. The r12 launcher hands over best.pt, the
    early-stopped state, which the directory reading could never reach."""
    p = Path(init)
    if p.is_file():
        return p, p.parent / "tokenizer.json"
    return p / "ckpt.pt", p / "tokenizer.json"


def load_core(init_dir, device, dropout, torch_module, gpt, config_type, gradient_checkpointing=None):
    """`gradient_checkpointing` None keeps the init's own setting; True or False overrides it. It
    changes memory and step time, not the gradients (torch.utils.checkpoint recomputes each block's
    forward in the backward pass; Chen et al., arXiv:1604.06174), so a core trained on a large card
    with it off can continue on a small one."""
    checkpoint = torch_module.load(init_paths(init_dir)[0], map_location="cpu", weights_only=True)
    checkpoint.pop("optimizer", None)
    overrides = {"dropout": dropout}
    if gradient_checkpointing is not None:
        overrides["gradient_checkpointing"] = bool(gradient_checkpointing)
    config = config_type(**{**checkpoint["config"], **overrides})
    model = gpt(config)
    model.load_state_dict(checkpoint["model"])
    return model.to(device), config, checkpoint.get("tokenizer_fingerprint")


def add_fim_sentinels(model, config, tokenizer, torch_module, sentinels):
    """Append FIM sentinel rows to a tied embedding, each the mean of the existing rows.

    Mean initialization is Hewitt's recommendation for expanding a trained
    vocabulary: it bounds how far the expanded model's next-token
    distribution moves from the original before any new token is seen, where
    small random rows can take most of the probability. The old rows are
    copied exactly, so ordinary ids embed as before.
    """
    old = model.lm_head.weight.data
    grown = torch_module.cat([old, old.mean(dim=0, keepdim=True).repeat(len(sentinels), 1)])
    head = torch_module.nn.Linear(old.shape[1], grown.shape[0], bias=False).to(old.device)
    head.weight.data.copy_(grown)
    model.lm_head = head
    model.transformer.wte.weight = model.lm_head.weight
    config.vocab_size = grown.shape[0]
    model.config.vocab_size = grown.shape[0]
    return tokenizer.with_sentinels(sentinels)


def configure_determinism(requested: bool, torch_module) -> dict:
    """Ask for deterministic kernels before any CUDA work, and say what was got.

    CUBLAS_WORKSPACE_CONFIG is read once, at the first cuBLAS call
    (aten/src/ATen/cuda/CublasHandlePool.cpp), so it must be in the
    environment before the model touches the device. The flag alone does not
    promise bit identity across releases, platforms or CPU versus GPU
    (docs.pytorch.org/docs/2.14/notes/randomness.html); it is for reruns on
    one machine. Off by default here so every recorded r7-r11 command keeps its
    old behaviour; train_distributed.py defaults it on for its own reasons.
    """
    if requested:
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", CUBLAS_WORKSPACE)
        torch_module.use_deterministic_algorithms(True, warn_only=False)
    return {"requested": bool(requested),
            "use_deterministic_algorithms": bool(torch_module.are_deterministic_algorithms_enabled()),
            "warn_only": bool(torch_module.is_deterministic_algorithms_warn_only_enabled()),
            "cublas_workspace_config": os.environ.get("CUBLAS_WORKSPACE_CONFIG"),
            "torch": str(torch_module.__version__), "cuda": torch_module.version.cuda}


def document_loss(model, rows, batch_size, torch_module, ignore_index: int) -> float:
    """Token-weighted mean loss over every document exactly once, in fp32."""
    was_training = model.training
    model.eval()
    total, count = 0.0, 0
    with torch_module.no_grad():
        for x, y in rows.in_order(batch_size):
            _, loss = model(x, y)
            n = int((y != ignore_index).sum())
            total += float(loss) * n
            count += n
    if was_training:
        model.train()
    return total / max(count, 1)


def save_kept(model, config, fingerprint, step, out_dir, torch_module) -> Path:
    """A weights-only copy of the model at `step`, written atomically beside the rolling checkpoint."""
    path = Path(out_dir) / f"ckpt-step-{step}.pt"
    temporary = path.with_name(path.name + ".tmp")
    torch_module.save({"model": model.state_dict(), "config": asdict(config),
                       "tokenizer_fingerprint": fingerprint, "step": step}, temporary)
    os.replace(temporary, path)
    return path


def nested(mapping, path):
    for key in path:
        mapping = mapping.get(key) if isinstance(mapping, dict) else None
    return mapping


def replay_rows(batch_size: int, frac: float) -> int:
    """Rows of every batch drawn from the source corpus: round(frac * batch).

    Ibrahim et al. (arXiv:2403.08763) replay 5% of the previous data under a
    weak distribution shift and 25% under a strong one, and report that the
    differences between fractions show early, so the fraction is a flag. It
    is exact per batch rather than a sampling probability, so the composition
    of every step is known. A fraction that leaves no replay row, or no target
    row, is refused by name rather than rounded into a run that replays nothing.
    """
    if not 0 < frac < 1:
        raise ValueError(f"--replay-frac must be strictly between 0 and 1, got {frac}")
    rows = int(round(frac * batch_size))
    if rows < 1 or rows >= batch_size:
        raise ValueError(f"--replay-frac {frac} of a batch of {batch_size} is {rows} rows; every batch "
                         f"needs at least one replay row and one target row, so raise --batch-size "
                         f"or move --replay-frac")
    return rows


def mix_batch(target, replay):
    """The rows one step trains on: the target rows, then the replay rows.

    The loss is a token mean over the whole batch, so the order does not
    matter to training; it is fixed so a recorded batch can be read back.
    """
    import torch
    (tx, ty), (rx, ry) = target, replay
    if tx.shape[1:] != rx.shape[1:] or ty.shape[1:] != ry.shape[1:]:
        raise ValueError(f"target rows are {tuple(tx.shape[1:])} wide and replay rows "
                         f"{tuple(rx.shape[1:])}; both must be one block")
    return torch.cat([tx, rx]), torch.cat([ty, ry])


class SourceWindows:
    """Block-size windows of one token sequence, cut as data.Corpus.get_batch
    cuts them, so a replay row is what pretraining showed the core.

    Kept apart from Corpus because the source corpus arrives already split
    (train.txt beside validation.txt) and a run may need only its validation
    half, to measure forgetting with no replay at all. Tokenised through
    data.cached_encode, so LOCALLM_TOKEN_CACHE spares the ~77 s the
    149M-character train split costs to encode (data.py's own measurement).
    """

    def __init__(self, tokenizer, text: str, device: str, what: str, torch_module):
        from data import cached_encode
        self.torch = torch_module
        self.ids = torch_module.tensor(cached_encode(tokenizer, text, what), dtype=torch_module.int32).to(device)

    def __len__(self) -> int:
        return int(self.ids.numel())

    def get_batch(self, batch_size: int, block_size: int, generator=None):
        hi = len(self) - block_size
        if hi < 1:
            raise ValueError(f"the source text holds {len(self)} tokens but block_size is {block_size}")
        torch = self.torch
        ix = torch.randint(hi, (batch_size,), device=self.ids.device, generator=generator)
        window = ix[:, None] + torch.arange(block_size + 1, device=self.ids.device)
        chunk = self.ids[window].long()
        return chunk[:, :-1].contiguous(), chunk[:, 1:].contiguous()


def source_losses(model, sources: dict, batch_size: int, block_size: int, iters: int, torch_module) -> dict:
    """Mean loss over fixed windows of each source split: the same windows on
    every call (train.EVAL_SEED, as train.estimate_loss does), so before and
    after are two measurements of one quantity, not two samples."""
    import train as core_train
    was_training = model.training
    model.eval()
    out = {}
    with torch_module.no_grad():
        for name, windows in sources.items():
            generator = torch_module.Generator(device=windows.ids.device.type).manual_seed(core_train.EVAL_SEED)
            total = 0.0
            for _ in range(iters):
                x, y = windows.get_batch(batch_size, block_size, generator=generator)
                _, loss = model(x, y)
                total += float(loss)
            out[name] = total / iters
    if was_training:
        model.train()
    return out


# The gate itself moved to locallm/heldout_gate.py (shipped; this script is not), 2026-09-27;
# re-exported here so every caller and test that spells it from this module still finds it.
from heldout_gate import refuse_unless_trainable  # noqa: E402


def load_pairs(path, eval_ids, dev_ids, split_path, corpus_text=None, corpus_path=None) -> list[dict]:
    """The preference pairs, refused by line when one names a held-out id, a dev id or a same-task source.

    The same gates the corpus passes through (loop_filter.validate_training_data
    over the prompt and both programs, plus the row's own task_id), with the dev
    split added: a pair that names a dev problem would teach the problem the
    stopping step is chosen on.

    With `corpus_text`, each pair's prompt + chosen must occur in it exactly as
    t/loop_locallm.py corpus writes a document (head + program): the likelihood
    term on the winner is the language-model loss on that corpus, and DPO's own
    recipe fits the reference on the preferred completions "to mitigate the
    distribution shift" (Rafailov et al., Section 4,
    ar5iv.labs.arxiv.org/html/2305.18290). A head written with --examples
    against a corpus built without, or a chosen program the corpus does not
    hold, is refused by line and named, never trained on.
    """
    rows = []
    refused = set(eval_ids) | set(dev_ids)
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"cannot train: {path}:{number}: not JSON: {error}") from error
        task_id = row.get("task_id") if isinstance(row, dict) else None
        if isinstance(task_id, bool) or not isinstance(task_id, int):
            raise ValueError(f"cannot train: {path}:{number}: a pair needs an integer task_id")
        for key in ("prompt", "chosen", "rejected"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f"cannot train: {path}:{number}: a pair needs a non-empty {key}")
        if row["chosen"].strip() == row["rejected"].strip():
            raise ValueError(f"cannot train: {path}:{number}: chosen and rejected are the same text")
        text = row["prompt"] + row["chosen"] + "\n" + row["rejected"]
        check = loop_filter.validate_training_data(text, refused, task_ids=[task_id])
        if not check.ok:
            reasons = []
            if check.held_out:
                reasons.append(f"names held-out or dev ids of {split_path}: "
                               f"{loop_filter.held_out_detail(check.held_out)}")
            if check.same_task_names or check.same_task_ids:
                reasons.append(loop_filter.same_task_detail(check))
            raise ValueError(f"cannot train: {path}:{number}: " + "; ".join(reasons))
        if corpus_text is not None and row["prompt"] + row["chosen"].strip("\r\n") not in corpus_text:
            part = "head" if row["prompt"] not in corpus_text else "chosen program"
            raise ValueError(f"cannot train: {path}:{number}: task_id {task_id}: the pair's {part} is not in "
                             f"{corpus_path}; a chosen side must be a corpus document byte for byte, head and "
                             f"program (the corpus and the pairs must be built from the same pool files and "
                             f"agree on --examples)")
        rows.append(row)
    if not rows:
        raise ValueError(f"cannot train: {path} holds no pairs")
    return rows


def sequence_logps(logits, targets, torch_module, ignore_index: int):
    """Per row, the sum of the log-probabilities of the targets where they are not ignored, in fp32.

    The DPO reference's _get_batch_logps
    (github.com/eric-mitchell/direct-preference-optimization, trainers.py):
    gather log_softmax at each label and sum over the unmasked labels; the
    prompt and the padding are masked. Our rows are already shifted by one
    (data.PairBatches), so no shift happens here.
    """
    logp = torch_module.log_softmax(logits.float(), dim=-1)
    mask = targets != ignore_index
    per_token = logp.gather(2, targets.clamp(min=0).unsqueeze(2)).squeeze(2)
    return (per_token * mask).sum(-1)


def dpop_loss(policy_chosen, policy_rejected, reference_chosen, reference_rejected,
              beta: float, lam: float, torch_module):
    """DPO-Positive, Smaug Eq. 3 (arXiv:2402.13228, ar5iv.labs.arxiv.org/html/2402.13228).

    -log sigma(beta * (log pi/pi_ref(chosen) - log pi/pi_ref(rejected)
                       - lambda * max(0, log pi_ref(chosen) - log pi(chosen))))

    The hinge sits INSIDE the log-sigmoid, under beta, as the paper writes it
    (its defaults: beta 0.3, lambda 50). It is zero while the chosen side is at
    or above its reference and grows as it falls below, which is what stops
    the DPO gradient from lowering every token after the edit (their Section
    3). The reward accuracy and margin are the DPO reference's, from the
    implicit rewards beta * (log pi - log pi_ref).
    """
    ratio_chosen = policy_chosen - reference_chosen
    ratio_rejected = policy_rejected - reference_rejected
    hinge = torch_module.clamp(reference_chosen - policy_chosen, min=0.0)
    logits = beta * (ratio_chosen - ratio_rejected - lam * hinge)
    losses = -torch_module.nn.functional.logsigmoid(logits)
    with torch_module.no_grad():
        detail = {"reward_accuracy": float((ratio_chosen > ratio_rejected).float().mean()),
                  "margin": float((beta * (ratio_chosen - ratio_rejected)).mean()),
                  "hinge": float(hinge.mean())}
    return losses.mean(), detail


def pair_logps(model, rows, batch_size, torch_module, ignore_index: int):
    """log p(chosen) and log p(rejected) for every pair in order, without gradients, in eval mode."""
    was_training = model.training
    model.eval()
    chosen, rejected = [], []
    with torch_module.no_grad():
        for _ix, xc, yc, xr, yr in rows.in_order(batch_size):
            logits, _ = model(torch_module.cat([xc, xr]))
            logps = sequence_logps(logits, torch_module.cat([yc, yr]), torch_module, ignore_index)
            chosen.append(logps[:len(xc)])
            rejected.append(logps[len(xc):])
    if was_training:
        model.train()
    return torch_module.cat(chosen), torch_module.cat(rejected)


def pair_forward(model, xc, yc, xr, yr, torch_module, ignore_index: int):
    """The policy's log p(chosen) and log p(rejected) for one pair batch: with gradients, without dropout.

    The reference is scored once in eval mode (pair_logps), so the policy's
    side of every ratio is scored the same way. With dropout on in this pass,
    log p_theta sat below log p_ref by the dropout deficit on every step, the
    DPOP hinge fired on that noise, and its gradient lifted the REJECTED side
    above its reference (+6.0 to +8.7 nats on the width-32 test fixture under
    --dropout 0.1, review of 2026-09-25) while pairs_chosen_below_reference
    still read 0. TRL's DPOTrainer disables dropout in the model and the
    reference model for the whole run by default (DPOConfig.disable_dropout,
    raw.githubusercontent.com/huggingface/trl/main/trl/trainer/dpo_config.py);
    here only the pair pass runs in eval mode, so the language-model loss
    keeps the recipe's --dropout and a run under --pref-loss none is
    unchanged. Eval mode turns dropout off and draws nothing from the
    generator; autograd is unaffected (gradient checkpointing, which model.GPT
    applies only while training, is off for this pass).
    """
    was_training = model.training
    model.eval()
    try:
        logits, _ = model(torch_module.cat([xc, xr]))
        logps = sequence_logps(logits, torch_module.cat([yc, yr]), torch_module, ignore_index)
    finally:
        if was_training:
            model.train()
    return logps[:len(xc)], logps[len(xc):]


def pair_summary(model, rows, reference, batch_size, beta, torch_module, ignore_index: int) -> dict:
    """The pair statistics one evaluation records: mean log-probabilities against the reference, accuracy, margin."""
    chosen, rejected = pair_logps(model, rows, batch_size, torch_module, ignore_index)
    reference_chosen, reference_rejected = reference
    ratio_chosen, ratio_rejected = chosen - reference_chosen, rejected - reference_rejected
    return {"pairs_chosen_logp": float(chosen.mean()), "pairs_rejected_logp": float(rejected.mean()),
            "pairs_chosen_ref_logp": float(reference_chosen.mean()),
            "pairs_rejected_ref_logp": float(reference_rejected.mean()),
            "pairs_reward_accuracy": float((ratio_chosen > ratio_rejected).float().mean()),
            "pairs_margin": float((beta * (ratio_chosen - ratio_rejected)).mean()),
            "pairs_chosen_below_reference": float((chosen < reference_chosen).float().mean()),
            # how far below, not only whether: the mean of the DPOP hinge over every
            # pair in eval mode. The hinge sits inside the log-sigmoid under beta
            # (Smaug Eq. 3), so once a pair's margin is large the term only bites
            # when lambda * deficit approaches that margin; a deficit under
            # margin / lambda is the hinge's slack, not a failure (measured
            # 2026-09-25 under --dropout 0.1: one pair 0.09 below at a margin of 28)
            "pairs_chosen_deficit": float(torch_module.clamp(reference_chosen - chosen, min=0.0).mean())}


def decay_matches(saved: dict, current: dict) -> bool:
    """A resume keeps the weight decay it started with.

    Runs recorded before 2026-09-29 have no "weight_decay" in their identities;
    they all ran at make_optimizer's 0.1, so a missing key reads as 0.1 rather
    than refusing every older resume.
    """
    return float(saved.get("weight_decay", 0.1)) == float(current.get("weight_decay", 0.1))


def restore_rng(state: dict, device: str, torch_module) -> None:
    """Put the saved generator states back, on the CPU where the generators keep them.

    state.pt is loaded with map_location=device, which moves every tensor in it
    to that device, the generator states included; torch.set_rng_state takes a
    CPU ByteTensor and nothing else ("RNG state must be a torch.ByteTensor",
    docs.pytorch.org torch.set_rng_state: "This function only works for CPU"),
    which is how the English pilot's arm B stage 2 refused its own resume on
    2026-09-29. train_distributed.py's restore had `.cpu()` from the start; this
    is the same. Window batches and dropout draw from the device's generator,
    so a GPU run that restored only the CPU stream replayed its batch sequence:
    both streams come back.
    """
    torch_module.set_rng_state(state["rng"].cpu())
    if device.startswith("cuda") and state.get("cuda_rng") is not None:
        torch_module.cuda.set_rng_state_all([s.cpu() for s in state["cuda_rng"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--init", type=Path, required=True,
                        help="checkpoint directory to continue (its ckpt.pt), or a weights-only checkpoint "
                             "file with the tokenizer beside it (best.pt, ckpt-step-N.pt)")
    parser.add_argument("--data", type=Path, required=True, help="corpus .txt")
    parser.add_argument("--split", type=Path, required=True,
                        help="evaluation split whose eval_ids must be absent from --data")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=500)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--block-size", type=int, default=512)
    parser.add_argument("--lr", type=float, default=3e-5,
                        help="low by default: this continues a trained core rather than starting one")
    parser.add_argument("--weight-decay", type=float, default=0.1,
                        help="AdamW decay on the matrices (train.make_optimizer): 0.1 is what every recorded "
                             "fine-tune ran with; a continued pretraining stage passes the pretraining recipe's "
                             "(the r12 sweep's 0.8 at lr 1e-3; its 0.1 control diverged, and so did the English "
                             "pilot's stage 2 at this default, 2026-09-29)")
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--dropout", type=float, default=0.0)
    parser.add_argument("--val-frac", type=float, default=0.1)
    parser.add_argument("--grad-clip", type=float, default=1.0)
    parser.add_argument("--eval-every", type=int, default=50)
    parser.add_argument("--eval-iters", type=int, default=20,
                        help="window mode only; document mode evaluates every document once")
    parser.add_argument("--log-every", type=int, default=25)
    parser.add_argument("--save-every", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1337, help="dropout and the order of the training batches")
    parser.add_argument("--split-seed", type=int, default=1337,
                        help="chooses the validation documents; fixed across --seed. To reproduce a run "
                             "from before schema 2, pass --split-by order --split-seed <its --seed>")
    parser.add_argument("--split-by", choices=("hash", "order"), default="hash",
                        help="hash: each document is held out by its own text (default); "
                             "order: the seeded shuffle every run before r12 used")
    parser.add_argument("--allow-short-holdout", action="store_true",
                        help="continue, and record it, when the holdout is under the floor "
                             "split_verdict uses; otherwise the run refuses and names the share")
    parser.add_argument("--deterministic", action="store_true",
                        help="torch.use_deterministic_algorithms(True) and CUBLAS_WORKSPACE_CONFIG before any CUDA use")
    parser.add_argument("--doc-batches", action="store_true",
                        help="one whole document per training row, padded, instead of random windows")
    parser.add_argument("--keep-every", type=int, default=0,
                        help="write a weights-only ckpt-step-N.pt every N steps (0: off)")
    parser.add_argument("--replay-data", type=Path,
                        help="the source corpus train.txt the core was pretrained on; --replay-frac of every "
                             "batch is drawn from it as block-size windows (Ibrahim et al., arXiv:2403.08763)")
    parser.add_argument("--replay-frac", type=float,
                        help="share of each batch's rows that come from --replay-data, exact per batch; "
                             "0.25 is the strong-shift figure")
    parser.add_argument("--source-validation", type=Path,
                        help="the source corpus validation.txt whose loss is recorded before and after the "
                             "fine-tune (run.json source_losses); the file beside --replay-data by default, "
                             "and on its own it measures forgetting without replay")
    parser.add_argument("--pairs", type=Path, default=None,
                        help="preference pairs jsonl {task_id, prompt, chosen, rejected} "
                             "(t/negatives_from_spec_disagreements.py); gated like --data and recorded")
    parser.add_argument("--pref-loss", choices=PREF_LOSSES, default="none",
                        help="dpop: add DPO-Positive on --pairs to the language-model loss; none: pairs are "
                             "loaded, gated and recorded only, and the run equals one without --pairs")
    parser.add_argument("--pref-beta", type=float, default=0.3, help="DPOP beta (Smaug's default 0.3)")
    parser.add_argument("--pref-lambda", type=float, default=50.0,
                        help="DPOP lambda on the chosen side's hinge (Smaug's default 50)")
    parser.add_argument("--pair-batch-size", type=int, default=4, help="pairs per step under --pref-loss dpop")
    parser.add_argument("--fim-rate", type=float, default=0.0,
                        help="share of training documents re-cut each epoch into fill-in-the-middle form "
                             "(arXiv:2207.14255); 0, the default, trains exactly as before")
    parser.add_argument("--fim-spm-rate", type=float, default=0.5,
                        help="of the FIM documents, the share in SPM order (the paper's joint training: 0.5)")
    parser.add_argument("--fim-span", choices=("char", "t"), default="char",
                        help="char: two uniform character cuts; t: a whole t clause or statement half the time")
    parser.add_argument("--gradient-checkpointing", action=argparse.BooleanOptionalAction, default=None,
                        help="recompute each block's activations in the backward pass instead of keeping them "
                             "(docs.pytorch.org/docs/stable/checkpoint.html; arXiv:1604.06174): the same "
                             "gradients, about half the peak memory and about 2.2x the step time here "
                             "(locallm/CORE-2026-09-19.md). Default: the init checkpoint's own setting. A core "
                             "trained on an 80 GB card with it off ran out of memory continuing at batch "
                             "16 x 2048 on a 16 GB card (2026-09-30)")
    parser.add_argument("--device", default=None)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.fim_rate <= 1 or not 0 <= args.fim_spm_rate <= 1:
        parser.error("--fim-rate and --fim-spm-rate must lie in [0, 1]")
    if (args.replay_data is None) != (args.replay_frac is None):
        parser.error("--replay-data and --replay-frac go together")
    if args.replay_data is not None and args.source_validation is None:
        args.source_validation = args.replay_data.with_name("validation.txt")

    try:
        eval_ids = {int(task_id) for task_id in json.loads(args.split.read_text(encoding="utf-8"))["eval_ids"]}
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read evaluation split {args.split}") from error
    data_text = args.data.read_text(encoding="utf-8")
    # with the dev split, as the replay data and the pairs are: the dev problems choose the stopping step by tests
    # passed, and --data alone went without them (the locallm review of 2026-12-16, finding T-3)
    refuse_unless_trainable(data_text, str(args.data), eval_ids, args.split,
                            loop_filter.r12_dev_ids(split_path=args.split))
    # Replay rows are training data, so the source text passes the gates --data
    # passes, plus the dev split, before torch loads. The validation text is
    # only ever scored.
    replay_text = source_text = None
    rows = 0
    if args.source_validation is not None:
        if not args.source_validation.is_file():
            raise ValueError(f"no source validation text at {args.source_validation}; pass "
                             f"--source-validation <validation.txt> (the file beside --replay-data is the default)")
        source_text = args.source_validation.read_text(encoding="utf-8")
    if args.replay_data is not None:
        replay_text = args.replay_data.read_text(encoding="utf-8")
        refuse_unless_trainable(replay_text, f"replay data {args.replay_data}", eval_ids, args.split,
                                loop_filter.r12_dev_ids(split_path=args.split))
        rows = replay_rows(args.batch_size, args.replay_frac)
    target_batch = args.batch_size - rows
    if args.pref_loss != "none" and args.pairs is None:
        raise ValueError(f"--pref-loss {args.pref_loss} needs --pairs; there is nothing to prefer")
    if args.pref_loss != "none" and (args.pref_beta <= 0 or args.pref_lambda < 0 or args.pair_batch_size < 1):
        raise ValueError("--pref-beta must be positive, --pref-lambda non-negative, --pair-batch-size at least 1")
    pair_rows = None
    if args.pairs is not None:
        pair_rows = load_pairs(args.pairs, eval_ids, loop_filter.r12_dev_ids(split_path=args.split), args.split,
                               corpus_text=data_text, corpus_path=args.data)

    import torch
    from data import (Corpus, DocumentBatches, FIMWindows, IGNORE_INDEX, PairBatches, SPLIT_CLOSE_ENOUGH,
                      _SPLIT_EPS, load_tokenizer, tokenizer_fingerprint)
    import fim
    from model import GPT, GPTConfig
    import train as core_train

    reproducibility = configure_determinism(args.deterministic, torch)   # before pick_device
    device = args.device or core_train.pick_device()
    args.out.mkdir(parents=True, exist_ok=True)
    tokenizer_source = init_paths(args.init)[1]
    tokenizer = load_tokenizer(tokenizer_source)
    torch.manual_seed(args.seed)
    if device.startswith("cuda"):
        torch.cuda.manual_seed_all(args.seed)
        torch.cuda.reset_peak_memory_stats()
    model, config, fingerprint = load_core(args.init, device, args.dropout, torch, GPT, GPTConfig,
                                           gradient_checkpointing=args.gradient_checkpointing)
    if fingerprint and fingerprint != tokenizer_fingerprint(tokenizer):
        raise ValueError("initialization checkpoint and its tokenizer disagree")
    if tokenizer.vocab_size != config.vocab_size:
        raise ValueError("tokenizer and embedding table disagree on vocabulary size")
    # The tokenizer this run writes out: the init's own, unless FIM had to add sentinels.
    sentinels_added = args.fim_rate > 0 and not fim.has_sentinels(tokenizer)
    if sentinels_added:
        if getattr(tokenizer, "sentinels", ()):
            raise ValueError(f"the init tokenizer carries other sentinels {tokenizer.sentinels}; "
                             f"FIM needs exactly {fim.SENTINELS}")
        tokenizer = add_fim_sentinels(model, config, tokenizer, torch, fim.SENTINELS)
    corpus = Corpus(data_text, tokenizer, device, val_frac=args.val_frac, grouped=True,
                    seed=args.split_seed, split_by=args.split_by)

    # The hash split's holdout is binomial in the split seed, so its share is
    # checked against the same floor split_verdict applies (0.8 of the request)
    # and recorded. A short holdout is refused by name, never trimmed or swapped.
    n_documents = len(corpus.train_docs) + len(corpus.val_docs)
    val_share = len(corpus.val_text) / max(len(corpus.train_text) + len(corpus.val_text), 1)
    floor = args.val_frac * SPLIT_CLOSE_ENOUGH
    short = val_share < floor - _SPLIT_EPS
    if short and not args.allow_short_holdout:
        raise SystemExit(
            f"the holdout is {val_share:.1%} of the corpus by characters ({len(corpus.val_docs)} of "
            f"{n_documents} documents), under the floor of {floor:.1%} for --val-frac {args.val_frac}: "
            f"choose another --split-seed (the hash split's size varies with it), raise --val-frac, "
            f"or pass --allow-short-holdout to record it and continue")
    if args.doc_batches:
        if not corpus.val_docs:
            raise SystemExit(f"no validation documents at --split-seed {args.split_seed} and --val-frac "
                             f"{args.val_frac}; nothing to evaluate on")
        train_rows = DocumentBatches(corpus.train_docs, tokenizer, args.block_size, args.seed, device,
                                     fim_rate=args.fim_rate, fim_spm_rate=args.fim_spm_rate,
                                     fim_span=args.fim_span)
        val_rows = DocumentBatches(corpus.val_docs, tokenizer, args.block_size, args.seed, device)
        batches = {"kind": "documents", **train_rows.record(),
                   "validation": {k: v for k, v in val_rows.record().items()
                                  if k in ("documents", "target_tokens", "cut_documents", "cut_tokens",
                                           "longest_tokens", "dropped_characters", "blank_line_documents")}}
        print(json.dumps({"doc_batches": batches}), flush=True)
    else:
        if len(corpus.train) <= args.block_size:
            raise ValueError("corpus is smaller than one training window")
        train_rows = val_rows = None
        batches = {"kind": "windows", "order_seed": args.seed, "block_size": args.block_size}
    fim_windows = None
    if args.fim_rate > 0 and not args.doc_batches:
        fim_windows = FIMWindows(corpus.train_docs, tokenizer, args.seed, args.fim_rate, device,
                                 args.fim_spm_rate, args.fim_span)
    fim_record = None
    if args.fim_rate > 0:
        fim_record = {"rate": args.fim_rate, "spm_rate": args.fim_spm_rate, "span": args.fim_span,
                      "sentinels": list(fim.SENTINELS), "sentinels_added": sentinels_added,
                      "applied": "per document" if args.doc_batches else "windows over a re-transformed stream",
                      "evaluation": "untransformed"}
    # The source corpus, for replay rows and for the forgetting measurement.
    # Replay rows are full windows while document rows are padded, so the share
    # of the loss the replay rows carry is larger than their share of the rows
    # under --doc-batches; the record states the estimate rather than the flag.
    source, replay_record, source_record = {}, None, None
    if source_text is not None:
        source["val"] = SourceWindows(tokenizer, source_text, device, "source-validation", torch)
        if len(source["val"]) <= args.block_size:
            raise ValueError(f"the source validation text holds {len(source['val'])} tokens, not one window")
        source_record = {"data": str(args.source_validation), "sha256": file_sha256(args.source_validation),
                         "tokens": len(source["val"]), "block_size": args.block_size,
                         "eval_iters": args.eval_iters, "windows": args.eval_iters * args.batch_size,
                         "eval_seed": core_train.EVAL_SEED}
    if replay_text is not None:
        source["train"] = SourceWindows(tokenizer, replay_text, device, "source-train", torch)
        if len(source["train"]) <= args.block_size:
            raise ValueError(f"the replay data holds {len(source['train'])} tokens, not one window")
        mean_target = train_rows.target_tokens / train_rows.documents if args.doc_batches else args.block_size
        share = rows * args.block_size / (rows * args.block_size + target_batch * mean_target)
        replay_record = {"data": str(args.replay_data), "sha256": file_sha256(args.replay_data),
                         "frac": args.replay_frac, "rows_per_batch": rows, "target_rows_per_batch": target_batch,
                         "row_share": rows / args.batch_size, "token_share_estimate": share,
                         "kind": "windows", "block_size": args.block_size, "train_tokens": len(source["train"])}
    # The pairs and, under dpop, the reference log-probabilities from a frozen
    # copy of --init, scored once (the pair set is tens of rows and the
    # reference is deterministic in eval mode, so it is not re-run every step
    # as the DPO reference trainer does). Under --pref-loss none nothing here
    # touches the model or the global generator: PairBatches draws its order
    # from its own generator, and the reference copy is not loaded at all
    # (GPT() initializes from the global stream before its weights are replaced).
    pairs_rows = pairs_reference = pairs_record = None
    init_sha256 = file_sha256(init_paths(args.init)[0])
    if pair_rows is not None:
        pair_rows, left_out = train_side_pairs(pair_rows, corpus.val_docs)
        if not pair_rows:
            raise ValueError(f"cannot train: every pair in {args.pairs} is a document this run's split holds out "
                             f"for validation ({len(left_out)} of them); there is nothing to prefer")
        pairs_rows = PairBatches(pair_rows, tokenizer, args.block_size, args.seed, device)
        pairs_record = {"file": str(args.pairs), "sha256": file_sha256(args.pairs), "loss": args.pref_loss,
                        "beta": args.pref_beta, "lambda": args.pref_lambda, "batch_size": args.pair_batch_size,
                        # the pair pass, policy and reference alike, runs without dropout (pair_forward);
                        # the top-level "dropout" is the language-model pass's
                        "dropout": 0.0,
                        # load_pairs refused any pair whose head + chosen program is not a document of --data
                        "chosen_in_corpus": True,
                        # and these were left out: their document is on the validation side (train_side_pairs)
                        "left_out_validation": {"pairs": len(left_out), "task_ids": sorted(left_out)},
                        "reference": {"init": str(args.init), "init_ckpt_sha256": init_sha256,
                                      "scored": args.pref_loss == "dpop"},
                        **pairs_rows.record()}
        if args.pref_loss == "dpop":
            reference_model, _, _ = load_core(args.init, device, 0.0, torch, GPT, GPTConfig)
            pairs_reference = pair_logps(reference_model, pairs_rows, args.pair_batch_size, torch, IGNORE_INDEX)
            del reference_model
        print(json.dumps({"pairs": pairs_record}), flush=True)
    optimizer = core_train.make_optimizer(model, args.lr, args.weight_decay)
    identities = {"init": str(args.init), "init_ckpt_sha256": init_sha256, "weight_decay": args.weight_decay,
                  "tokenizer_file_sha256": file_sha256(tokenizer_source),
                  "tokenizer_fingerprint": tokenizer_fingerprint(tokenizer),
                  "corpus": str(args.data), "corpus_sha256": file_sha256(args.data),
                  "evaluation_split": str(args.split), "evaluation_split_sha256": file_sha256(args.split),
                  "corpus_train_tokens": int(len(corpus.train)),
                  "corpus_val_tokens": int(len(corpus.val)),
                  "split": {"mode": corpus.split_mode, "by": corpus.split_by, "val_frac": args.val_frac,
                            "seed": args.split_seed, "train_documents": len(corpus.train_docs),
                            "val_documents": len(corpus.val_docs),
                            "train_sha256": text_sha256(corpus.train_text),
                            "val_sha256": text_sha256(corpus.val_text),
                            "val_char_share": val_share, "floor": floor,
                            "short_holdout_allowed": bool(short and args.allow_short_holdout)},
                  "split_seed": args.split_seed, "batches": batches, "reproducibility": reproducibility,
                  "config": asdict(config), "parameters": sum(p.numel() for p in model.parameters()),
                  "steps": args.steps, "batch_size": args.batch_size,
                  "block_size": args.block_size, "lr": args.lr, "warmup": args.warmup,
                  "dropout": args.dropout, "grad_clip": args.grad_clip, "eval_iters": args.eval_iters,
                  "keep_every": args.keep_every,
                  "replay": replay_record, "source_validation": source_record,
                  "seed": args.seed, "pairs": pairs_record, "fim": fim_record}
    state_path, start, kept = args.out / "state.pt", 0, []
    if args.resume and state_path.exists():
        state = torch.load(state_path, map_location=device, weights_only=False)
        if state.get("schema") != SCHEMA:
            raise ValueError(f"cannot resume: state.pt has schema {state.get('schema')}, whose holdout "
                             f"followed --seed; this script writes schema {SCHEMA}")
        check_resume(state["identities"], identities)
        model.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        restore_rng(state, device, torch)
        if pairs_reference is not None and state.get("pairs_reference") is not None:
            # the values the run started with, so a resumed run continues against the same reference
            pairs_reference = tuple(t.to(device) for t in state["pairs_reference"])
        start, kept = state["step"], list(state.get("kept", []))
    (args.out / "run.json").write_text(json.dumps(
        {"schema": SCHEMA, "status": "running", "device": device,
         "identities": identities, "kept": kept}, indent=2, sort_keys=True) + "\n")
    # Copied now rather than at the end, so a kept step is loadable while the run is still going.
    if sentinels_added:
        tokenizer.save(args.out / "tokenizer.json")
    else:
        shutil.copyfile(tokenizer_source, args.out / "tokenizer.json")
    autocast = (torch.autocast(device_type="cuda", dtype=torch.bfloat16)
                if core_train.wants_bf16(device) else torch.autocast("cpu", enabled=False))

    def evaluate() -> dict:
        if args.doc_batches:
            out = {"train": document_loss(model, train_rows, args.batch_size, torch, IGNORE_INDEX),
                   "val": document_loss(model, val_rows, args.batch_size, torch, IGNORE_INDEX)}
        else:
            out = dict(core_train.estimate_loss(model, corpus, args.batch_size, args.block_size, args.eval_iters))
        if pairs_reference is not None:
            out.update(pair_summary(model, pairs_rows, pairs_reference, args.pair_batch_size, args.pref_beta,
                                    torch, IGNORE_INDEX))
        return out

    def save_state(step):
        torch.save({"schema": SCHEMA, "model": model.state_dict(),
                    "optimizer": optimizer.state_dict(), "step": step,
                    "identities": identities, "rng": torch.get_rng_state(),
                    "cuda_rng": torch.cuda.get_rng_state_all() if device.startswith("cuda") else None,
                    "pairs_reference": (tuple(t.detach().cpu() for t in pairs_reference)
                                        if pairs_reference is not None else None),
                    "kept": kept}, state_path)

    metrics = (args.out / "metrics.jsonl").open("a")
    initial = evaluate()
    source_before = (source_losses(model, source, args.batch_size, args.block_size, args.eval_iters, torch)
                     if source else None)
    started, step, losses = time.monotonic(), start, dict(initial)
    model.train()
    try:
        while step < args.steps:
            if args.doc_batches:
                inputs, targets = train_rows.get_batch(step, target_batch)
            elif fim_windows is not None:
                inputs, targets = fim_windows.get_batch(target_batch, args.block_size)
            else:
                inputs, targets = corpus.get_batch("train", target_batch, args.block_size)
            if rows:
                inputs, targets = mix_batch((inputs, targets), source["train"].get_batch(rows, args.block_size))
            lr = core_train.cosine_lr(step, args.warmup, args.steps, args.lr, args.lr / 10)
            for group in optimizer.param_groups:
                group["lr"] = lr
            preference = None
            with autocast:
                _, loss = model(inputs, targets)
                lm_loss = loss
                if pairs_reference is not None:
                    # the language-model loss on the corpus is the likelihood
                    # term (Iterative RPO's NLL on the winners, arXiv:2404.19733);
                    # the DPOP hinge keeps the chosen side at its reference or above
                    ix, xc, yc, xr, yr = pairs_rows.get_batch(step, args.pair_batch_size)
                    # without dropout, as the reference was scored (pair_forward)
                    policy_chosen, policy_rejected = pair_forward(model, xc, yc, xr, yr, torch, IGNORE_INDEX)
                    pref_loss, preference = dpop_loss(policy_chosen, policy_rejected,
                                                      pairs_reference[0][ix], pairs_reference[1][ix],
                                                      args.pref_beta, args.pref_lambda, torch)
                    loss = lm_loss + pref_loss
            if not torch.isfinite(loss):
                raise RuntimeError(f"non-finite loss at step {step}")
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), args.grad_clip)
            optimizer.step()
            step += 1
            if step % args.eval_every == 0 or step == args.steps:
                losses = evaluate()
                model.train()
            if step % args.log_every == 0 or step == args.steps:
                record = {"step": step, "lr": lr, "train_step_loss": float(loss.detach()),
                          **{key: float(value) for key, value in losses.items()},
                          "eval": "documents" if args.doc_batches else "windows",
                          "seconds": time.monotonic() - started}
                if args.doc_batches:
                    record["epoch"] = step // train_rows.batches_per_epoch(target_batch)
                if preference is not None:
                    record.update({"lm_step_loss": float(lm_loss.detach()), "pref_step_loss": float(pref_loss.detach()),
                                   "pref_reward_accuracy": preference["reward_accuracy"],
                                   "pref_margin": preference["margin"], "pref_hinge": preference["hinge"]})
                metrics.write(json.dumps(record, sort_keys=True) + "\n")
                metrics.flush()
                print(json.dumps(record), flush=True)
            if args.keep_every and step % args.keep_every == 0:
                path = save_kept(model, config, identities["tokenizer_fingerprint"], step, args.out, torch)
                kept.append({"step": step, "file": path.name})
            if step % args.save_every == 0:
                save_state(step)
    except BaseException as error:
        (args.out / "run.json").write_text(json.dumps(
            {"schema": SCHEMA, "status": "failed", "error": repr(error)[:400],
             "identities": identities, "step": step, "kept": kept}, indent=2, sort_keys=True) + "\n")
        raise
    finally:
        metrics.close()
    save_state(step)
    torch.save({"model": model.state_dict(), "config": asdict(config),
                "tokenizer_fingerprint": identities["tokenizer_fingerprint"]},
               args.out / "ckpt.pt")
    train_seconds = time.monotonic() - started
    source_after = (source_losses(model, source, args.batch_size, args.block_size, args.eval_iters, torch)
                    if source else None)
    report = {"schema": SCHEMA, "status": "complete", "device": device,
              "identities": identities, "initial_losses": initial, "final_losses": losses,
              "kept": kept, "steps_run": step - start, "train_seconds": train_seconds,
              "peak_allocated_bytes": (torch.cuda.max_memory_allocated()
                                       if device.startswith("cuda") else 0)}
    if source:
        report["source_losses"] = {"before": source_before, "after": source_after}
    if pairs_reference is not None:
        # every pair's final and reference log-probabilities, so the DPOP
        # property (no chosen side below its reference) can be read per pair
        final_chosen, final_rejected = pair_logps(model, pairs_rows, args.pair_batch_size, torch, IGNORE_INDEX)
        report["pairs_final"] = {"chosen_logp": final_chosen.tolist(), "rejected_logp": final_rejected.tolist(),
                                 "chosen_ref_logp": pairs_reference[0].tolist(),
                                 "rejected_ref_logp": pairs_reference[1].tolist()}
    (args.out / "run.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"out": str(args.out), "parameters": identities["parameters"],
                      "train_tokens": identities["corpus_train_tokens"],
                      "split": {"by": corpus.split_by, "seed": args.split_seed,
                                "val_documents": len(corpus.val_docs), "val_char_share": round(val_share, 4)},
                      "batches": batches["kind"], "deterministic": reproducibility["use_deterministic_algorithms"],
                      "replay": None if replay_record is None else
                      {k: replay_record[k] for k in ("rows_per_batch", "target_rows_per_batch", "token_share_estimate")},
                      "source": report.get("source_losses"),
                      "pairs": ({"file": pairs_record["file"], "pairs": pairs_record["pairs"],
                                 "loss": pairs_record["loss"]} if pairs_record else None),
                      "initial": initial, "final": losses,
                      "seconds": round(report["train_seconds"], 1)}))


if __name__ == "__main__":
    main()
