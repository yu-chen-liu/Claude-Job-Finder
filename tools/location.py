from __future__ import annotations

# Keywords that indicate a fully-remote position.
_REMOTE_KEYWORDS = {"遠端", "遠程", "Remote", "remote", "WFH", "居家"}


def location_match(
    job_location: str | None,
    criteria_locations: list[str],
    remote_ok: bool = True,
) -> bool:
    """Return True if *job_location* is acceptable given the criteria.

    Matching rules
    --------------
    1. If *criteria_locations* is empty, every location passes.
    2. Remote jobs (location contains a remote keyword, or is blank) pass
       whenever *remote_ok* is True.
    3. For each location spec in *criteria_locations*:
       - Bidirectional substring match:
           spec in job_loc  →  e.g. "台北市" matches "台北市南港區"
           job_loc in spec  →  e.g. "台北市" (bare) matches spec "台北市南港區"
                                    so ambiguous bare-city jobs are not dropped
       - The special tokens "遠端"/"遠程"/"Remote" in *criteria_locations*
         are treated as remote indicators (same as *remote_ok*).

    Examples
    --------
    criteria_locations = ["台北市南港區", "新北市", "遠端"]

    "台北市南港區"  → True   (exact match)
    "台北市信義區"  → False  (different district)
    "台北市"       → True   (bare city — can't rule out 南港; kept for Claude)
    "新北市板橋區"  → True   (spec "新北市" is prefix of job loc)
    "遠端工作"      → True   (remote keyword)
    ""             → True   (blank → assume remote / location TBD)
    "台中市"       → False  (not in any spec)
    """
    if not criteria_locations:
        return True

    loc = (job_location or "").strip()

    # ------------------------------------------------------------------
    # Remote check
    # ------------------------------------------------------------------
    is_remote = not loc or any(kw in loc for kw in _REMOTE_KEYWORDS)
    if is_remote and remote_ok:
        return True

    # ------------------------------------------------------------------
    # Location spec matching
    # ------------------------------------------------------------------
    for spec in criteria_locations:
        # Treat explicit "遠端"-style entries as remote flags
        if spec in _REMOTE_KEYWORDS:
            if is_remote and remote_ok:
                return True
            continue

        # Bidirectional substring: spec is a prefix/suffix of loc, or vice-versa.
        # This means:
        #   "台北市" ⊂ "台北市南港區"  → spec is less specific than job loc → pass
        #   "台北市南港區" ⊃ "台北市"  → job loc is less specific than spec → pass
        #   "台北市南港區" vs "台北市信義區" → neither contains the other → fail
        if spec in loc or loc in spec:
            return True

    return False
