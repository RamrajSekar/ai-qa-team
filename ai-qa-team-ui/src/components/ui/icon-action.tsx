"use client";

import Link from "next/link";
import { Archive, Bug, Check, CheckCheck, CircleHelp, Copy, Eye, Link2, List, Pencil, Play, RefreshCw, Send, Trash2, Video, X, XCircle } from "lucide-react";
import styles from "./icon-action.module.css";

const icons = { view: Eye, review: Eye, edit: Pencil, archive: Archive, delete: Trash2, remove: Trash2, record: Play, recording: Video, bug: Bug, link: Link2, bugs: List,
  approve: Check, approveAll: CheckCheck, reject: X, rejectAll: XCircle, clarify: CircleHelp, refresh: RefreshCw, submit: Send, clone: Copy };
type Action = keyof typeof icons;

export function IconAction({ action, label, href, onClick, disabled = false }: {
  action: Action; label: string; href?: string; onClick?: () => void; disabled?: boolean;
}) {
  const Icon = icons[action];
  const className = `workspace-button ${styles.button} ${action === "delete" || action === "remove" ? "design-danger" : ""}`;
  const icon = <Icon size={17} aria-hidden="true" focusable="false" />;
  return href && !disabled
    ? <Link className={className} href={href} title={label} aria-label={label}>{icon}</Link>
    : <button type="button" className={className} title={label} aria-label={label} disabled={disabled} onClick={onClick}>{icon}</button>;
}
