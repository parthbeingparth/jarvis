import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export type PipTone = 'live' | 'auth' | 'off' | 'alert';

const PIP: Record<PipTone, string> = {
  live: 'bg-green-400 shadow-[0_0_6px_#4ade80]',
  auth: 'bg-jarvis-gold shadow-[0_0_6px_#ffb545]',
  off: 'bg-jarvis-cyan/30',
  alert: 'bg-red-400 shadow-[0_0_6px_#f87171]',
};

export function StatusPip({ tone }: { tone: PipTone }) {
  return (
    <span
      className={`pointer-events-none absolute right-0.5 bottom-0.5 h-1.5 w-1.5 rounded-full ${PIP[tone]}`}
    />
  );
}

export type TipSide = 'right' | 'left' | 'bottom' | 'top';

function tipPoint(rect: DOMRect, side: TipSide): { x: number; y: number; side: TipSide } {
  let resolved = side;
  if (side === 'bottom' && rect.bottom + 36 > window.innerHeight) resolved = 'top';
  if (side === 'top' && rect.top < 36) resolved = 'bottom';
  if (resolved === 'left') return { x: rect.left - 10, y: rect.top + rect.height / 2, side: resolved };
  if (resolved === 'right') return { x: rect.right + 10, y: rect.top + rect.height / 2, side: resolved };
  if (resolved === 'top') return { x: rect.left + rect.width / 2, y: rect.top - 10, side: resolved };
  return { x: rect.left + rect.width / 2, y: rect.bottom + 8, side: resolved };
}

function tipTransform(side: TipSide): string {
  if (side === 'left') return '-translate-x-full -translate-y-1/2';
  if (side === 'right') return '-translate-y-1/2';
  if (side === 'top') return '-translate-x-1/2 -translate-y-full';
  return '-translate-x-1/2';
}

export function useHoverTip(preferred: TipSide) {
  const hostRef = useRef<HTMLElement | null>(null);
  const [tip, setTip] = useState<{ x: number; y: number; side: TipSide } | null>(null);

  const hide = useCallback(() => {
    hostRef.current = null;
    setTip(null);
  }, []);

  const show = useCallback(
    (el: HTMLElement) => {
      hostRef.current = el;
      setTip(tipPoint(el.getBoundingClientRect(), preferred));
    },
    [preferred],
  );

  useEffect(() => {
    if (!tip) return;
    const onMove = (event: PointerEvent) => {
      const host = hostRef.current;
      if (!host) {
        setTip(null);
        return;
      }
      const rect = host.getBoundingClientRect();
      const pad = 8;
      if (
        event.clientX < rect.left - pad ||
        event.clientX > rect.right + pad ||
        event.clientY < rect.top - pad ||
        event.clientY > rect.bottom + pad
      ) {
        hide();
      }
    };
    const onLeaveWindow = () => hide();
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerdown', hide);
    window.addEventListener('blur', hide);
    document.addEventListener('mouseleave', onLeaveWindow);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerdown', hide);
      window.removeEventListener('blur', hide);
      document.removeEventListener('mouseleave', onLeaveWindow);
    };
  }, [tip, hide]);

  return { tip, show, hide };
}

export function HoverTip({
  text,
  tip,
}: {
  text: string;
  tip: { x: number; y: number; side: TipSide } | null;
}) {
  if (!tip) return null;
  return createPortal(
    <span
      className={`pointer-events-none fixed z-[80] whitespace-nowrap font-orbitron text-[10px]
                  tracking-[0.22em] uppercase text-jarvis-bright glow-text ${tipTransform(tip.side)}`}
      style={{ left: tip.x, top: tip.y }}
      data-testid="hud-tooltip"
    >
      {text}
    </span>,
    document.body,
  );
}

export function IconButton({
  title,
  testId,
  onClick,
  children,
  active,
  className = '',
  tipSide = 'right',
  buttonType = 'button',
}: {
  title: string;
  testId?: string;
  onClick?: () => void;
  children: ReactNode;
  active?: boolean;
  className?: string;
  tipSide?: TipSide;
  buttonType?: 'button' | 'submit';
}) {
  const { tip, show, hide } = useHoverTip(tipSide);
  const classes = `relative flex h-9 w-9 items-center justify-center text-jarvis-cyan/80
    transition-colors hover:text-jarvis-bright ${active ? 'text-jarvis-gold' : ''} ${className}`;
  const handlers = {
    onPointerEnter: (event: { currentTarget: HTMLElement }) => show(event.currentTarget),
    onPointerLeave: hide,
  };

  if (onClick || buttonType === 'submit') {
    return (
      <button
        type={buttonType}
        aria-label={title}
        onClick={onClick}
        data-testid={testId}
        className={classes}
        {...handlers}
      >
        {children}
        <HoverTip text={title} tip={tip} />
      </button>
    );
  }
  return (
    <div aria-label={title} data-testid={testId} className={classes} {...handlers}>
      {children}
      <HoverTip text={title} tip={tip} />
    </div>
  );
}

export function SvgIcon({ d, paths }: { d?: string; paths?: string[] }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
      {d ? <path d={d} /> : null}
      {(paths || []).map((path) => (
        <path key={path.slice(0, 24)} d={path} />
      ))}
    </svg>
  );
}

export const ICONS = {
  speakerOn:
    'M3 10v4a1 1 0 0 0 1 1h2.6l3.7 3.1c.5.4 1.2 0 1.2-.7V6.6c0-.7-.7-1.1-1.2-.7L6.6 9H4a1 1 0 0 0-1 1zm13.5 2a3.5 3.5 0 0 0-1.8-3.1v6.2A3.5 3.5 0 0 0 16.5 12zm2.5 0c0 2.3-1.2 4.3-3 5.5v2.2A7.5 7.5 0 0 0 22 12a7.5 7.5 0 0 0-6-7.7v2.2c1.8 1.2 3 3.2 3 5.5z',
  speakerOff:
    'M16.5 12a3.5 3.5 0 0 0-1.2-2.6l-1.1 1.1A2 2 0 0 1 15 12v.2l1.5 1.5c0-.2 0-.5 0-.7zM19 12c0 .7-.1 1.4-.4 2l1.2 1.2c.7-1 .1-2.1.2-3.2A7.5 7.5 0 0 0 16 4.3v2.2c1.8 1.2 3 3.2 3 5.5zM4.3 3 3 4.3 7.7 9H4a1 1 0 0 0-1 1v4a1 1 0 0 0 1 1h2.6l3.7 3.1c.5.4 1.2 0 1.2-.7v-5.4L16.7 19l1.3-1.3L4.3 3z',
  gear: 'M19.1 12.9a7.6 7.6 0 0 0 .1-.9 7.6 7.6 0 0 0-.1-.9l2.1-1.6a.5.5 0 0 0 .1-.6l-2-3.5a.5.5 0 0 0-.6-.2l-2.5 1a7.3 7.3 0 0 0-1.6-.9l-.4-2.6a.5.5 0 0 0-.5-.4h-4a.5.5 0 0 0-.5.4l-.4 2.6c-.6.2-1.1.5-1.6.9l-2.5-1a.5.5 0 0 0-.6.2l-2 3.5a.5.5 0 0 0 .1.6L4.9 11c0 .3-.1.6-.1.9s.1.6.1.9L2.8 14.4a.5.5 0 0 0-.1.6l2 3.5a.5.5 0 0 0 .6.2l2.5-1c.5.4 1 .7 1.6.9l.4 2.6a.5.5 0 0 0 .5.4h4a.5.5 0 0 0 .5-.4l.4-2.6c.6-.2 1.1-.5 1.6-.9l2.5 1a.5.5 0 0 0 .6-.2l2-3.5a.5.5 0 0 0-.1-.6zM12 15.5A3.5 3.5 0 1 1 12 8.5a3.5 3.5 0 0 1 0 7z',
  send: 'M3.4 20.6 21 12 3.4 3.4 3 10.1 15 12 3 13.9z',
  globe:
    'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 2c.7 0 2.4 1.8 3.1 5H8.9C9.6 5.8 11.3 4 12 4zm-4.3 7a13 13 0 0 0 0 2h8.6a13 13 0 0 0 0-2zm1.2 6C8.6 18.2 6.9 16.4 6.2 13h6.2c-.5 2.6-1.8 4.6-3.5 5zM12 20c-.7 0-2.4-1.8-3.1-5h6.2C14.4 18.2 12.7 20 12 20z',
  monitor:
    'M20 3H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h6v2H8v2h8v-2h-2v-2h6a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2zm0 12H4V5h16z',
  pulse:
    'M22 12h-3l-2 7-4-14-3 7H2v2h9l2-4.5 3.2 11.2L19.5 14H22z',
  mail: 'M20 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2zm0 4-8 5L4 8V6l8 5 8-5z',
  calendar:
    'M19 4h-1V2h-2v2H8V2H6v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2zm0 16H5V10h14zm0-12H5V6h14z',
  github:
    'M12 2C6.5 2 2 6.6 2 12.2c0 4.5 2.9 8.3 6.9 9.6.5.1.7-.2.7-.5v-1.7c-2.8.6-3.4-1.4-3.4-1.4-.4-1.1-1.1-1.4-1.1-1.4-.9-.6.1-.6.1-.6 1 .1 1.5 1 1.5 1 .9 1.6 2.4 1.1 3 .9.1-.7.4-1.1.6-1.4-2.2-.3-4.6-1.1-4.6-5 0-1.1.4-2 1-2.7-.1-.3-.4-1.3.1-2.7 0 0 .8-.3 2.8 1a9.4 9.4 0 0 1 5 0c2-1.3 2.8-1 2.8-1 .5 1.4.2 2.4.1 2.7.6.7 1 1.6 1 2.7 0 3.9-2.3 4.7-4.6 5 .4.3.7 1 .7 2v3c0 .3.2.6.7.5A10.2 10.2 0 0 0 22 12.2C22 6.6 17.5 2 12 2z',
  music:
    'M12 3v10.6A3.5 3.5 0 1 0 14 17V8h4V3z',
  briefcase:
    'M20 7h-4V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2H4a2 2 0 0 0-2 2v3h20V9a2 2 0 0 0-2-2zM10 5h4v2h-4zm12 7H2v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2z',
  wrench:
    'M22.7 19.1 13.6 10a6 6 0 0 0-7.8-7.8l3.1 3.1-2.1 2.1-3.1-3.1A6 6 0 0 0 10 13.6l9.1 9.1a1.5 1.5 0 0 0 2.1 0l1.5-1.5a1.5 1.5 0 0 0 0-2.1z',
  folder:
    'M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8z',
  chip: 'M9 2v2H7a2 2 0 0 0-2 2v2H3v2h2v2H3v2h2v2a2 2 0 0 0 2 2h2v2h2v-2h2v2h2v-2h2a2 2 0 0 0 2-2v-2h2v-2h-2v-2h2V8h-2V6a2 2 0 0 0-2-2h-2V2h-2v2h-2V2zm8 6v8H7V8z',
  brain:
    'M13 3a4 4 0 0 1 3.8 5.1A3.5 3.5 0 0 1 20 11.5c0 1.4-.8 2.6-2 3.2V17a3 3 0 0 1-3 3h-1v2h-2v-7.1A4 4 0 0 1 13 3zm-2 0a4 4 0 0 0-3.8 5.1A3.5 3.5 0 0 0 4 11.5c0 1.4.8 2.6 2 3.2V17a3 3 0 0 0 3 3h1v2h2v-7.1A4 4 0 0 0 11 3z',
  shield:
    'M12 2 4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5z',
  wave: 'M3 12h2c0-4 3-7 7-7s7 3 7 7h2c0-5.5-4.5-10-10-10S3 6.5 3 12zm9 9a7 7 0 0 1-7-7h2a5 5 0 0 0 10 0h2a7 7 0 0 1-7 7z',
};

export function capabilityIcon(id: string): string {
  switch (id) {
    case 'browser':
      return ICONS.globe;
    case 'desktop':
      return ICONS.monitor;
    case 'diagnostics':
      return ICONS.pulse;
    case 'gmail':
      return ICONS.mail;
    case 'calendar':
      return ICONS.calendar;
    case 'github':
      return ICONS.github;
    case 'spotify':
      return ICONS.music;
    case 'linkedin':
      return ICONS.briefcase;
    case 'self_dev':
      return ICONS.wrench;
    case 'workshop':
      return ICONS.folder;
    default:
      return ICONS.chip;
  }
}

export function statusTone(status: string): PipTone {
  if (status === 'live' || status === 'online' || status === 'connected') return 'live';
  if (status === 'needs_auth' || status === 'warming') return 'auth';
  if (status === 'offline' || status === 'alert') return 'alert';
  return 'off';
}
