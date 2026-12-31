// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/SliceFields.tsx
//
// Form fields shared by the slice form and its option panels.

"use client";

import { useId, type ReactNode, type Ref } from "react";

const SELECT_CLASS =
  "mt-2 w-full rounded-lg border border-slate-700/70 bg-slate-900/80 px-3 py-2.5 text-base text-slate-100 outline-none transition focus:border-emerald-500 disabled:cursor-not-allowed disabled:opacity-50";

export function NumberField({
  label,
  value,
  onChange,
  min = 0,
  disabled = false,
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
  min?: number;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="text-base font-medium text-slate-100">{label}</label>
      <input
        id={id}
        type="number"
        min={min}
        value={value}
        disabled={disabled}
        onChange={(event) => {
          const raw = event.target.value;
          const parsed = Number(raw || min);
          onChange(Math.max(min, Number.isFinite(parsed) ? parsed : min));
        }}
        className={SELECT_CLASS}
      />
    </div>
  );
}

export function OptionalNumberField({
  label,
  value,
  onChange,
  min = 0,
  disabled = false,
}: {
  label: string;
  value: number | "";
  onChange: (value: number | "") => void;
  min?: number;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="text-base font-medium text-slate-100">{label}</label>
      <input
        id={id}
        type="number"
        min={min}
        value={value}
        placeholder="No limit"
        disabled={disabled}
        onChange={(event) => {
          const raw = event.target.value;
          if (raw === "") {
            onChange("");
            return;
          }

          const parsed = Number(raw);
          onChange(Math.max(min, Number.isFinite(parsed) ? parsed : min));
        }}
        className="mt-2 w-full rounded-lg border border-slate-700/70 bg-slate-900/80 px-3 py-2.5 text-base text-slate-100 outline-none transition placeholder:text-slate-400 focus:border-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
      />
    </div>
  );
}

/** A labelled select with a fixed id (the slice form's selects are addressed by id). */
export function SelectField<T extends string>({
  id,
  label,
  value,
  onChange,
  disabled = false,
  footer,
  children,
}: {
  id: string;
  label: string;
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
  /** Help text shown under the select. */
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className="text-base font-medium text-slate-100">
        {label}
      </label>
      <select id={id}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as T)}
        className={SELECT_CLASS}
      >
        {children}
      </select>
      {footer}
    </div>
  );
}

/** A required text input that turns amber and swaps its hint for an error after a failed submit. */
export function RequiredTextField({
  id,
  label,
  value,
  onChange,
  inputRef,
  placeholder,
  showError,
  errorText,
  hintText,
  disabled,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  inputRef: Ref<HTMLInputElement>;
  placeholder: string;
  showError: boolean;
  errorText: string;
  hintText: string;
  disabled: boolean;
}) {
  return (
    <div>
      <label htmlFor={id}
        className={`text-base font-medium ${showError ? "text-amber-300" : "text-slate-100"}`}
      >
        {label}
      </label>

      <input id={id}
        ref={inputRef}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className={`mt-2 w-full rounded-lg border bg-slate-900/80 px-3 py-2.5 text-base text-slate-100 outline-none transition placeholder:text-slate-400 disabled:cursor-not-allowed disabled:opacity-50 ${
          showError
            ? "border-amber-400 focus:border-amber-300"
            : "border-slate-700/70 focus:border-emerald-500"
        }`}
      />

      {showError ? (
        <p className="mt-1 text-sm text-amber-300">{errorText}</p>
      ) : (
        <p className="mt-1 text-sm text-slate-300">{hintText}</p>
      )}
    </div>
  );
}

/** The bordered card every option group sits in: a title, one line of help, then its fields. */
export function OptionsCard({
  title,
  description,
  gridClassName,
  footer,
  children,
}: {
  title: string;
  description: string;
  gridClassName: string;
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="rounded-xl border border-slate-700/60 bg-slate-900/30 p-4">
      <div className="text-base font-medium text-slate-100">{title}</div>
      <p className="mt-1 text-sm text-slate-400">{description}</p>
      <div className={`mt-4 grid gap-5 ${gridClassName}`}>{children}</div>
      {footer}
    </div>
  );
}
