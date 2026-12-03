"""KLUE-MRC sufficiency inference for the search filter PoC.
No network access, no API server, no relevance prediction. Scores are uncalibrated.
"""
from pathlib import Path
import json
import re
import unicodedata
import math


def clean(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def build_windows(tokenizer, query, title, body, max_len=256, stride=64, max_windows=64):
    """Replicate repository token windows: [CLS] Q [SEP] T + body slice [SEP]."""
    q, t, b = map(clean, (query, title, body))
    q_ids = tokenizer.encode(q, add_special_tokens=False)
    t_ids = tokenizer.encode(t, add_special_tokens=False)
    if not q_ids or not b:
        raise ValueError("missing_query_or_body")
    budget = max_len - len(q_ids) - len(t_ids) - 3
    if budget <= stride:
        raise ValueError("query_title_exceeds_budget")
    enc = tokenizer(b, add_special_tokens=False, return_offsets_mapping=True, truncation=False,
                    verbose=False)
    ids, offsets = enc["input_ids"], enc["offset_mapping"]
    if not ids:
        raise ValueError("empty_body_tokens")
    if len(ids) > budget + (max_windows - 1) * (budget - stride):
        raise ValueError("too_many_windows")
    windows = []
    start = 0
    while True:
        end = min(start + budget, len(ids))
        cs, ce = offsets[start][0], offsets[end - 1][1]
        seq = [tokenizer.cls_token_id, *q_ids, tokenizer.sep_token_id, *t_ids,
               *ids[start:end], tokenizer.sep_token_id]
        windows.append({"window_idx":len(windows), "input_ids":seq,
                        "char_start":cs, "char_end":ce, "text":b[cs:ce]})
        if end == len(ids):
            break
        start += budget - stride
    return windows


def decide(scores, threshold):
    """Provisional page policy: preserve if ANY window is sufficient; never auto-delete."""
    if not scores or any(not math.isfinite(s) or not 0 <= s <= 1 for s in scores):
        return "defer", None
    peak = max(scores)
    return ("keep" if peak >= threshold else "blur_candidate"), peak


class SufficiencyPredictor:
    def __init__(self, package_dir, device=None, batch_size=16):
        import torch
        from transformers import AutoTokenizer, AutoModelForSequenceClassification
        p = Path(package_dir)
        self.config = json.loads((p / "inference_config.json").read_text(encoding="utf-8"))
        self.threshold = float(self.config["threshold"])
        self.tokenizer = AutoTokenizer.from_pretrained(p / "model", local_files_only=True, use_fast=True)
        self.model = AutoModelForSequenceClassification.from_pretrained(p / "model", local_files_only=True).float()
        assert self.model.config.num_labels == 2
        assert self.config["label_to_id"] == {"불충분":0, "충분":1}
        self.torch = torch
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.model.to(self.device).eval()
        self.batch_size = batch_size

    def score_windows(self, windows):
        torch = self.torch
        out = []
        with torch.inference_mode():
            for i in range(0, len(windows), self.batch_size):
                seqs = [w["input_ids"] for w in windows[i:i+self.batch_size]]
                width = math.ceil(max(map(len, seqs))/8)*8
                ids = torch.full((len(seqs),width), self.tokenizer.pad_token_id, dtype=torch.long)
                mask = torch.zeros_like(ids)
                for j, seq in enumerate(seqs):
                    ids[j,:len(seq)] = torch.tensor(seq, dtype=torch.long)
                    mask[j,:len(seq)] = 1
                logits = self.model(input_ids=ids.to(self.device), attention_mask=mask.to(self.device)).logits.float()
                out.extend(logits.softmax(dim=-1)[:,1].cpu().tolist())
        return out

    def predict(self, query, title, body, *, relevance_passed=None, extraction_ok=False, include_windows=False):
        """Call only after upstream relevance and extraction checks. Unknown is NOT negative.
        Text offsets refer to normalized body, not the raw HTML. No claim of factual correctness.
        """
        result = {"action":"defer", "reason":None, "p_sufficient":None,
                  "n_windows":0, "threshold":self.threshold, "model":"full_imp_cap2"}
        if relevance_passed is not True:
            result["reason"] = "relevance_not_confirmed"; return result
        if extraction_ok is not True:
            result["reason"] = "body_extraction_not_confirmed"; return result
        if not all(isinstance(x,str) for x in (query,title,body)):
            result["reason"] = "invalid_text"; return result
        # Engineering safeguard only; not a tuned statistical cutoff.
        if len(clean(body)) < self.config["min_body_chars"]:
            result["reason"] = "body_too_short"; return result
        try:
            windows = build_windows(self.tokenizer,query,title,body,self.config["max_len"],
                                    self.config["stride"],self.config["max_windows"])
        except ValueError as exc:
            result["reason"] = str(exc); return result
        scores = self.score_windows(windows)
        action, peak = decide(scores,self.threshold)
        result.update(action=action,reason="max_window_score" if action!="defer" else "invalid_scores",
                      p_sufficient=peak,n_windows=len(windows))
        if include_windows:
            result["windows"] = [{k:v for k,v in w.items() if k!="input_ids"}|{"p_sufficient":float(s)} for w,s in zip(windows,scores)]
        return result
