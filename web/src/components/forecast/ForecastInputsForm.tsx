/**
 * Operator inputs of the FORECAST what-if: added volume (bbl), pump rate (bpm) and the magnitude
 * thresholds (Mw), with a "use the core defaults" option that omits `m_values`.
 *
 * Controlled: the panel owns the draft text and checks it (`forecast/inputs.ts`). Each field is
 * labelled, shows its unit in `--text-muted`, and carries its bounds or its error as the
 * description. The form never submits; requests follow the inputs automatically.
 */
import { useId, type ReactNode } from "react";

import { FORECAST_BOUNDS, type DraftCheck, type ForecastDraft } from "../../forecast/inputs";
import { formatNumber } from "../../util/format";

export interface ForecastInputsFormProps {
  readonly draft: ForecastDraft;
  readonly errors: DraftCheck["errors"];
  readonly onDraftChange: (patch: Partial<ForecastDraft>) => void;
  readonly onReset: () => void;
  /** Magnitudes of the last result computed with the core defaults, as text; "" when unknown. */
  readonly defaultMagnitudesText: string;
}

const VOLUME_HINT = `${formatNumber(FORECAST_BOUNDS.vAddBbl.min)} to ${formatNumber(FORECAST_BOUNDS.vAddBbl.max)} bbl`;
const RATE_HINT = `Above ${formatNumber(FORECAST_BOUNDS.rateBpm.exclusiveMin)}, up to ${formatNumber(FORECAST_BOUNDS.rateBpm.max)} bpm`;
const MAGNITUDE_HINT = `Up to ${FORECAST_BOUNDS.maxMValues} values from Mw ${formatNumber(FORECAST_BOUNDS.mw.min)} to ${formatNumber(FORECAST_BOUNDS.mw.max)}, separated by commas.`;

function fieldBoxClass(invalid: boolean, disabled = false): string {
  return [
    "flex min-w-0 items-center rounded-md border",
    "focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-ecto",
    invalid ? "border-tl-yellow/70" : "border-border",
    disabled ? "bg-surface" : "bg-surface-2",
  ].join(" ");
}

const INPUT_CLASS =
  "num min-w-0 flex-1 bg-transparent px-2 py-1.5 text-sm text-text placeholder:text-text-muted focus-visible:outline-none disabled:cursor-not-allowed disabled:text-text-muted";

function FieldNote({ id, error, children }: { id: string; error: string | null; children: ReactNode }) {
  return (
    <p id={id} className={`text-[11px] leading-snug ${error !== null ? "text-tl-yellow" : "text-text-muted"}`}>
      {error ?? children}
    </p>
  );
}

interface NumberFieldProps {
  readonly label: string;
  readonly unit: string;
  readonly value: string;
  readonly onChange: (value: string) => void;
  readonly error: string | null;
  readonly hint: string;
  readonly min: number;
  readonly max: number;
  readonly step: number;
  readonly name: string;
}

function NumberField({ label, unit, value, onChange, error, hint, min, max, step, name }: NumberFieldProps) {
  const id = useId();
  const noteId = `${id}-note`;
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <label htmlFor={id} className="text-xs text-text-muted">
        {label} <span className="sr-only">({unit})</span>
      </label>
      <div className={fieldBoxClass(error !== null)}>
        <input
          id={id}
          name={name}
          type="number"
          inputMode="decimal"
          min={min}
          max={max}
          step={step}
          value={value}
          onChange={(event) => onChange(event.currentTarget.value)}
          aria-invalid={error !== null}
          aria-describedby={noteId}
          className={INPUT_CLASS}
        />
        <span aria-hidden="true" className="num pr-2 text-xs text-text-muted">
          {unit}
        </span>
      </div>
      <FieldNote id={noteId} error={error}>
        {hint}
      </FieldNote>
    </div>
  );
}

export function ForecastInputsForm({
  draft,
  errors,
  onDraftChange,
  onReset,
  defaultMagnitudesText,
}: ForecastInputsFormProps) {
  const titleId = useId();
  const magnitudesId = useId();
  const magnitudesNoteId = `${magnitudesId}-note`;
  const magnitudeError = draft.useDefaultM ? null : errors.magnitudes;

  return (
    <form
      noValidate
      aria-labelledby={titleId}
      onSubmit={(event) => event.preventDefault()}
      className="flex flex-col gap-3 rounded-md border border-border bg-bg/40 p-3"
      data-role="forecast-inputs"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h3 id={titleId} className="text-xs font-semibold tracking-wide text-text">
          What if we pump more?
        </h3>
        <button
          type="button"
          onClick={onReset}
          className="rounded px-1.5 py-0.5 text-[11px] text-text-muted hover:bg-surface-2 hover:text-text"
        >
          Reset inputs
        </button>
      </div>

      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.5fr)]">
        <NumberField
          label="Added volume"
          unit="bbl"
          name="v_add_bbl"
          value={draft.volume}
          onChange={(volume) => onDraftChange({ volume })}
          error={errors.volume}
          hint={VOLUME_HINT}
          min={FORECAST_BOUNDS.vAddBbl.min}
          max={FORECAST_BOUNDS.vAddBbl.max}
          step={50}
        />
        <NumberField
          label="Pump rate"
          unit="bpm"
          name="rate_bpm"
          value={draft.rate}
          onChange={(rate) => onDraftChange({ rate })}
          error={errors.rate}
          hint={RATE_HINT}
          min={0}
          max={FORECAST_BOUNDS.rateBpm.max}
          step={0.5}
        />

        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={magnitudesId} className="text-xs text-text-muted">
            Magnitude thresholds <span className="sr-only">(Mw, comma-separated)</span>
          </label>
          <div className={fieldBoxClass(magnitudeError !== null, draft.useDefaultM)}>
            <span aria-hidden="true" className="num pl-2 text-xs text-text-muted">
              Mw
            </span>
            <input
              id={magnitudesId}
              name="m_values"
              type="text"
              autoComplete="off"
              spellCheck={false}
              disabled={draft.useDefaultM}
              value={draft.useDefaultM ? defaultMagnitudesText : draft.magnitudes}
              placeholder={draft.useDefaultM ? "shutin_core defaults" : "e.g. 0.5, 1, 1.5"}
              onChange={(event) => onDraftChange({ magnitudes: event.currentTarget.value })}
              aria-invalid={magnitudeError !== null}
              aria-describedby={magnitudesNoteId}
              className={INPUT_CLASS}
            />
          </div>
          <label className="inline-flex cursor-pointer items-center gap-1.5 self-start text-[11px] text-text-muted hover:text-text">
            <input
              type="checkbox"
              checked={draft.useDefaultM}
              onChange={(event) => {
                const useDefaultM = event.currentTarget.checked;
                onDraftChange(
                  useDefaultM
                    ? { useDefaultM }
                    : { useDefaultM, magnitudes: draft.magnitudes.trim() === "" ? defaultMagnitudesText : draft.magnitudes },
                );
              }}
              className="size-3.5 accent-ecto"
            />
            Use the core defaults
          </label>
          <FieldNote id={magnitudesNoteId} error={magnitudeError}>
            {draft.useDefaultM ? "Thresholds chosen by shutin_core" : MAGNITUDE_HINT}
          </FieldNote>
        </div>
      </div>
    </form>
  );
}
