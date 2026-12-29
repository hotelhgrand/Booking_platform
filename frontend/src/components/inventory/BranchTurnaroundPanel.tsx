import { Clock, Save, Sparkles } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useAsyncData } from "../../hooks/useAsyncData.ts";
import {
  fetchBranchTurnaroundSettings,
  updateBranchTurnaround,
} from "../../services/branchesApi.ts";
import type { BranchTurnaroundSetting } from "../../types/api";
import { Button } from "../common/Button.tsx";
import { Card, CardBody } from "../common/Card.tsx";

const PRESET_MINUTES = [0, 15, 30, 45, 60] as const;

export interface BranchTurnaroundPanelProps {
  selectedBranchId?: number | null;
  onUpdated?: (updated: BranchTurnaroundSetting, message: string) => void;
}

export function BranchTurnaroundPanel({
  selectedBranchId = null,
  onUpdated,
}: BranchTurnaroundPanelProps) {
  const settingsState = useAsyncData(
    (signal) => fetchBranchTurnaroundSettings(selectedBranchId, signal),
    [selectedBranchId]
  );

  const branches = settingsState.data ?? [];
  const [activeBranchId, setActiveBranchId] = useState<number | null>(null);
  const [minutesInput, setMinutesInput] = useState<string>("0");
  const [reasonInput, setReasonInput] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; message: string } | null>(
    null
  );

  useEffect(() => {
    if (branches.length === 0) {
      setActiveBranchId(null);
      return;
    }
    const matched =
      (selectedBranchId ? branches.find((b) => b.id === selectedBranchId) : null) ??
      branches.find((b) => b.id === activeBranchId) ??
      branches[0];
    if (matched) {
      setActiveBranchId(matched.id);
      setMinutesInput(String(matched.cleaning_buffer_minutes ?? 0));
    }
  }, [branches, selectedBranchId, activeBranchId]);

  const currentBranch = branches.find((b) => b.id === activeBranchId) ?? null;

  const handleBranchSwitch = (nextId: number) => {
    setActiveBranchId(nextId);
    setFeedback(null);
    const target = branches.find((b) => b.id === nextId);
    if (target) {
      setMinutesInput(String(target.cleaning_buffer_minutes ?? 0));
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!currentBranch) {
      return;
    }
    const parsed = Number(minutesInput.trim());
    if (!Number.isInteger(parsed) || parsed < 0 || parsed > 1440) {
      setFeedback({
        type: "error",
        message: "Turnaround buffer must be a whole number between 0 and 1440 minutes.",
      });
      return;
    }

    setSaving(true);
    setFeedback(null);
    try {
      const res = await updateBranchTurnaround(currentBranch.id, {
        cleaning_buffer_minutes: parsed,
        ...(reasonInput.trim() ? { reason: reasonInput.trim() } : {}),
      });
      setReasonInput("");
      setFeedback({ type: "success", message: res.message });
      settingsState.reload();
      onUpdated?.(res.branch, res.message);
    } catch (err) {
      setFeedback({
        type: "error",
        message: err instanceof Error ? err.message : "Could not save turnaround buffer.",
      });
    } finally {
      setSaving(false);
    }
  };

  if (settingsState.loading && branches.length === 0) {
    return null;
  }
  if (settingsState.error && branches.length === 0) {
    return (
      <div className="avail-banner avail-banner-error" role="alert" style={{ marginBottom: "var(--space-4)" }}>
        <span>{settingsState.error}</span>
      </div>
    );
  }
  if (!currentBranch) {
    return null;
  }

  return (
    <Card style={{ marginBottom: "var(--space-4)" }}>
      <CardBody>
        <div className="ops-section-header" style={{ marginBottom: "var(--space-3)" }}>
          <div className="ops-section-title-group">
            <span className="eyebrow">Turnaround &amp; Housekeeping Policy</span>
            <h2 style={{ fontSize: "1.1rem", display: "flex", alignItems: "center", gap: "8px" }}>
              <Clock size={18} aria-hidden="true" />
              Branch Cleaning &amp; Turnaround Buffer
            </h2>
            <p className="ops-status-note">
              Prevent back-to-back double allocations immediately after checkout. Example: with a
              30-minute buffer, a stay ending at 6:00 PM blocks the room until 6:30 PM.
            </p>
          </div>
          <span className="badge badge-gold">
            <Sparkles size={13} aria-hidden="true" />
            Current: {currentBranch.cleaning_buffer_minutes} min
          </span>
        </div>

        {feedback ? (
          <div
            className={`avail-banner ${
              feedback.type === "success" ? "avail-banner-success" : "avail-banner-error"
            }`}
            style={{ marginBottom: "var(--space-3)" }}
            role={feedback.type === "error" ? "alert" : "status"}
          >
            <span>{feedback.message}</span>
          </div>
        ) : null}

        <form onSubmit={handleSubmit} className="filter-bar" style={{ alignItems: "flex-end", marginBottom: 0 }}>
          {branches.length > 1 ? (
            <div className="field-group" style={{ minWidth: "200px" }}>
              <label htmlFor="turnaround-branch-select" className="field-label">
                Branch
              </label>
              <select
                id="turnaround-branch-select"
                className="select"
                value={currentBranch.id}
                onChange={(e) => handleBranchSwitch(Number(e.target.value))}
                disabled={saving}
              >
                {branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.cleaning_buffer_minutes} min)
                  </option>
                ))}
              </select>
            </div>
          ) : null}

          <div className="field-group" style={{ minWidth: "170px" }}>
            <label htmlFor="turnaround-buffer-minutes" className="field-label">
              Turnaround Buffer (minutes)
            </label>
            <input
              id="turnaround-buffer-minutes"
              type="number"
              min={0}
              max={1440}
              step={5}
              className="input"
              value={minutesInput}
              onChange={(e) => setMinutesInput(e.target.value)}
              disabled={saving}
            />
          </div>

          <div className="field-group" style={{ flex: 1, minWidth: "220px" }}>
            <label htmlFor="turnaround-reason" className="field-label">
              Update Reason (optional, audited)
            </label>
            <input
              id="turnaround-reason"
              type="text"
              maxLength={500}
              className="input"
              placeholder="e.g. Standard housekeeping sanitization window"
              value={reasonInput}
              onChange={(e) => setReasonInput(e.target.value)}
              disabled={saving}
            />
          </div>

          <div className="field-group">
            <span className="field-label">Quick Presets</span>
            <div className="detail-badges-row" style={{ margin: 0 }}>
              {PRESET_MINUTES.map((mins) => (
                <button
                  key={mins}
                  type="button"
                  className={`segment-btn ${
                    Number(minutesInput) === mins ? "segment-btn-active" : ""
                  }`}
                  onClick={() => setMinutesInput(String(mins))}
                  disabled={saving}
                >
                  {mins}m
                </button>
              ))}
            </div>
          </div>

          <Button type="submit" variant="primary" size="sm" disabled={saving}>
            <Save size={14} aria-hidden="true" />
            {saving ? "Saving..." : "Save Buffer"}
          </Button>
        </form>
      </CardBody>
    </Card>
  );
}
