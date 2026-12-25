/**
 * Inline SVG icons (Lucide-style 24 px grid, 2 px stroke). Decorative: every one sits next to a text
 * label, so they are hidden from screen readers. Size comes from the parent (`[&_svg]:size-4` in
 * buttons) or from className.
 */
import type { SVGProps } from "react";

import { cn } from "@/lib/utils";

type IconProps = SVGProps<SVGSVGElement>;

function Icon({ className, children, ...props }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
      className={cn("size-4 shrink-0", className)}
      {...props}
    >
      {children}
    </svg>
  );
}

export function MicIcon({ muted = false, ...props }: IconProps & { muted?: boolean }) {
  return (
    <Icon {...props}>
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
      {muted && <path d="M4 4l16 16" />}
    </Icon>
  );
}

export function PhoneIcon({ down = false, className, ...props }: IconProps & { down?: boolean }) {
  return (
    <Icon className={cn(down && "rotate-[135deg]", className)} fill="currentColor" stroke="none" {...props}>
      <path d="M6.6 3.5c.5 0 .9.3 1.1.7l1.3 3c.2.5.1 1-.3 1.4l-1.4 1.2a10 10 0 0 0 4.9 4.9l1.2-1.4c.4-.4.9-.5 1.4-.3l3 1.3c.4.2.7.6.7 1.1v2.4c0 .7-.5 1.2-1.2 1.2A14.3 14.3 0 0 1 3.5 4.7c0-.7.5-1.2 1.2-1.2h1.9Z" />
    </Icon>
  );
}

export function PlayIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M7 4.5v15l12-7.5-12-7.5Z" />
    </Icon>
  );
}

export function PauseIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M9 5v14M15 5v14" />
    </Icon>
  );
}

export function CheckIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M5 12.5l4.5 4.5L19 7.5" />
    </Icon>
  );
}

export function XIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M6 6l12 12M18 6L6 18" />
    </Icon>
  );
}

/** A small filled dot for "live" or "callable" status, next to its text label. */
export function StatusDot({ className }: { className?: string }) {
  return <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full bg-current", className)} />;
}
