"use client";

import { Dialog, DialogContent, DialogDescription, DialogTitle } from "./dialog";
import { cn } from "@/lib/utils";

/** Shared workspace modal: focus trap, Escape, focus restoration and scroll bounds. */
export function WorkspaceDialog({ open, onClose, title, description, className, busy = false, children,
  visibleHeader = false, heading, actions }: {
  open: boolean; onClose: () => void; title: string; description?: string;
  className?: string; busy?: boolean; children: React.ReactNode;
  visibleHeader?: boolean; heading?: string; actions?: React.ReactNode;
}) {
  return <Dialog open={open} onOpenChange={value => { if (!value && !busy) onClose(); }}>
    <DialogContent className={cn("workspace-dialog", visibleHeader && "workspace-sectioned-dialog", className)}
      {...(!description ? { "aria-describedby": undefined } : {})}
      onPointerDownOutside={event => event.preventDefault()}>
      {visibleHeader ? <>
        <header className="workspace-dialog-heading">
          <DialogTitle className={heading ? "sr-only" : "workspace-dialog-title"}>{title}</DialogTitle>
          {heading && <h2 className="workspace-dialog-title">{heading}</h2>}
          {description && <DialogDescription>{description}</DialogDescription>}
        </header>
        <div className="workspace-dialog-body">{children}</div>
        {actions && <footer className="workspace-dialog-actions">{actions}</footer>}
      </> : <>
        <DialogTitle className="sr-only">{title}</DialogTitle>
        {description && <DialogDescription className="sr-only">{description}</DialogDescription>}
        {children}
      </>}
    </DialogContent>
  </Dialog>;
}
