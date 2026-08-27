import { useEffect, useRef } from 'react';
import { useJarvisStore, type SpeechEnvelope } from '../store/jarvisStore';

/**
 * JARVIS as depicted in Age of Ultron: a slowly rotating amber sphere built
 * from a dense web of glowing filaments, with light pulses travelling the
 * connections and tendrils drifting off the surface.
 */

type Vec3 = { x: number; y: number; z: number };

interface Node {
  base: Vec3;
  shell: number;
  phase: number;
}

interface Edge {
  a: number;
  b: number;
  strength: number;
}

interface Pulse {
  edge: number;
  t: number;
  speed: number;
}

interface Tendril {
  node: number;
  length: number;
  phase: number;
  sway: number;
}

// The canvas must stay wide enough for the halo and tendrils to fade to zero
// before the edge, otherwise the glow clips into a visible square.
const SIZE = 440;
const RADIUS = SIZE * 0.25;
const HALO_RADIUS = RADIUS * 1.85;
const FOV = 520;
const SHELLS = [
  { scale: 1, count: 170 },
  { scale: 0.74, count: 90 },
  { scale: 0.46, count: 46 },
];

function fibonacciSphere(count: number, radius: number): Vec3[] {
  const points: Vec3[] = [];
  const increment = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = count === 1 ? 0 : 1 - (i / (count - 1)) * 2;
    const ring = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = increment * i;
    points.push({
      x: Math.cos(theta) * ring * radius,
      y: y * radius,
      z: Math.sin(theta) * ring * radius,
    });
  }
  return points;
}

function buildNodes(): Node[] {
  const nodes: Node[] = [];
  SHELLS.forEach((shell, shellIndex) => {
    for (const point of fibonacciSphere(shell.count, RADIUS * shell.scale)) {
      nodes.push({ base: point, shell: shellIndex, phase: Math.random() * Math.PI * 2 });
    }
  });
  return nodes;
}

function buildEdges(nodes: Node[]): Edge[] {
  const edges: Edge[] = [];
  const maxDist = RADIUS * 0.36;
  const maxPerNode = 4;

  for (let i = 0; i < nodes.length; i++) {
    let linked = 0;
    for (let j = i + 1; j < nodes.length && linked < maxPerNode; j++) {
      const a = nodes[i].base;
      const b = nodes[j].base;
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const dz = a.z - b.z;
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (dist < maxDist) {
        edges.push({ a: i, b: j, strength: 1 - dist / maxDist });
        linked++;
      }
    }
  }
  return edges;
}

function rotate(p: Vec3, yaw: number, pitch: number): Vec3 {
  const cosY = Math.cos(yaw);
  const sinY = Math.sin(yaw);
  const x = p.x * cosY - p.z * sinY;
  const zY = p.x * sinY + p.z * cosY;

  const cosX = Math.cos(pitch);
  const sinX = Math.sin(pitch);
  const y = p.y * cosX - zY * sinX;
  const z = p.y * sinX + zY * cosX;

  return { x, y, z };
}

/**
 * Loudness of the line being spoken at this instant, or null when JARVIS is
 * silent or the envelope has run out. Sampling the waveform the orchestrator
 * rendered is what makes the core move on the words themselves; a sine wave
 * looks alive but is visibly unrelated to what is being said.
 */
function envelopeLevel(envelope: SpeechEnvelope | null): number | null {
  if (!envelope || envelope.frames.length === 0) return null;
  const index = Math.floor((Date.now() - envelope.startedAt) / envelope.hopMs);
  if (index < 0 || index >= envelope.frames.length) return null;
  return envelope.frames[index];
}

export function JarvisCore() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const frameRef = useRef<number>(0);
  const voiceState = useJarvisStore((s) => s.voiceState);
  const speechEnvelope = useJarvisStore((s) => s.speechEnvelope);
  // Read through a ref so state changes don't restart the animation
  const voiceRef = useRef(voiceState);
  voiceRef.current = voiceState;
  const envelopeRef = useRef(speechEnvelope);
  envelopeRef.current = speechEnvelope;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = SIZE * dpr;
    canvas.height = SIZE * dpr;
    canvas.style.width = `${SIZE}px`;
    canvas.style.height = `${SIZE}px`;
    ctx.scale(dpr, dpr);

    const nodes = buildNodes();
    const edges = buildEdges(nodes);
    const pulses: Pulse[] = Array.from({ length: 26 }, () => ({
      edge: Math.floor(Math.random() * edges.length),
      t: Math.random(),
      speed: 0.004 + Math.random() * 0.012,
    }));
    const tendrils: Tendril[] = Array.from({ length: 14 }, () => ({
      node: Math.floor(Math.random() * SHELLS[0].count),
      length: 0.18 + Math.random() * 0.3,
      phase: Math.random() * Math.PI * 2,
      sway: 0.6 + Math.random() * 1.4,
    }));

    const cx = SIZE / 2;
    const cy = SIZE / 2;
    const projected = nodes.map(() => ({ x: 0, y: 0, depth: 0, scale: 1 }));

    let yaw = 0;
    let pitch = 0.32;
    let time = 0;
    // Eased so voice transitions ramp rather than snap
    let energy = 0.45;

    function draw() {
      const state = voiceRef.current;
      const processing = state === 'processing';
      const base = state === 'speaking' ? 1 : state === 'listening' ? 0.78 : processing ? 0.88 : 0.4;
      const spokenLevel = state === 'speaking' ? envelopeLevel(envelopeRef.current) : null;

      let target: number;
      if (spokenLevel !== null) {
        // Never falls to nothing between words: the sphere should look like it
        // is speaking, not switching off in every gap.
        target = 0.55 + spokenLevel * 0.65;
      } else if (processing) {
        // Thinking throbs instead of holding steady, so it's obvious at a glance
        // that JARVIS is working rather than waiting
        target = base + Math.sin(time * 3.4) * 0.16;
      } else {
        target = base;
      }
      // Syllables need a quick attack to read as speech; everything else eases.
      const follow = spokenLevel !== null ? 0.34 : processing ? 0.14 : 0.06;
      energy += (target - energy) * follow;

      time += 0.016;
      yaw += 0.0022 + energy * 0.0034 + (processing ? 0.004 : 0);
      pitch = 0.3 + Math.sin(time * 0.22) * 0.13;

      ctx!.clearRect(0, 0, SIZE, SIZE);
      ctx!.globalCompositeOperation = 'lighter';

      const breathe = 1 + Math.sin(time * (0.7 + energy * 1.8)) * 0.022 * (0.5 + energy);

      for (let i = 0; i < nodes.length; i++) {
        const node = nodes[i];
        // Per-node shimmer keeps the web from looking rigid
        const wobble = 1 + Math.sin(time * 1.5 + node.phase) * 0.02;
        const scaled = {
          x: node.base.x * breathe * wobble,
          y: node.base.y * breathe * wobble,
          z: node.base.z * breathe * wobble,
        };
        const r = rotate(scaled, yaw, pitch);
        const perspective = FOV / (FOV + r.z);
        projected[i].x = cx + r.x * perspective;
        projected[i].y = cy + r.y * perspective;
        projected[i].depth = (r.z + RADIUS) / (RADIUS * 2);
        projected[i].scale = perspective;
      }

      // Outer halo, drawn as a circle so no rectangular edge can show
      const halo = ctx!.createRadialGradient(cx, cy, RADIUS * 0.25, cx, cy, HALO_RADIUS);
      halo.addColorStop(0, `rgba(255, 150, 40, ${0.16 + energy * 0.14})`);
      halo.addColorStop(0.55, `rgba(255, 120, 20, ${0.05 + energy * 0.05})`);
      halo.addColorStop(1, 'rgba(255, 110, 10, 0)');
      ctx!.beginPath();
      ctx!.arc(cx, cy, HALO_RADIUS, 0, Math.PI * 2);
      ctx!.fillStyle = halo;
      ctx!.fill();

      // Filament web
      for (const edge of edges) {
        const pa = projected[edge.a];
        const pb = projected[edge.b];
        const depth = (pa.depth + pb.depth) / 2;
        const alpha = (0.06 + depth * 0.34) * edge.strength * (0.55 + energy * 0.75);
        ctx!.beginPath();
        ctx!.moveTo(pa.x, pa.y);
        ctx!.lineTo(pb.x, pb.y);
        ctx!.strokeStyle = `rgba(255, ${Math.round(150 + depth * 70)}, ${Math.round(50 + depth * 60)}, ${alpha})`;
        ctx!.lineWidth = 0.5 + depth * 0.7;
        ctx!.stroke();
      }

      // Tendrils drifting off the surface
      for (const tendril of tendrils) {
        const p = projected[tendril.node];
        const anchor = nodes[tendril.node].base;
        const drift = Math.sin(time * tendril.sway + tendril.phase);
        const reach = 1 + tendril.length * (1 + drift * 0.3) * (0.6 + energy * 0.7);
        const tip = rotate(
          { x: anchor.x * reach, y: anchor.y * reach, z: anchor.z * reach },
          yaw,
          pitch,
        );
        const tipPerspective = FOV / (FOV + tip.z);
        const tipX = cx + tip.x * tipPerspective;
        const tipY = cy + tip.y * tipPerspective;
        const ctrlX = (p.x + tipX) / 2 + drift * 16;
        const ctrlY = (p.y + tipY) / 2 - drift * 12;

        ctx!.beginPath();
        ctx!.moveTo(p.x, p.y);
        ctx!.quadraticCurveTo(ctrlX, ctrlY, tipX, tipY);
        ctx!.strokeStyle = `rgba(255, 190, 110, ${(0.05 + p.depth * 0.16) * (0.5 + energy)})`;
        ctx!.lineWidth = 0.7;
        ctx!.stroke();

        ctx!.beginPath();
        ctx!.arc(tipX, tipY, 1.1, 0, Math.PI * 2);
        ctx!.fillStyle = `rgba(255, 225, 170, ${(0.18 + p.depth * 0.4) * (0.4 + energy)})`;
        ctx!.fill();
      }

      // Nodes
      for (let i = 0; i < nodes.length; i++) {
        const p = projected[i];
        const node = nodes[i];
        const twinkle = 0.72 + Math.sin(time * 2.4 + node.phase) * 0.28;
        const alpha = (0.14 + p.depth * 0.68) * twinkle * (0.5 + energy * 0.7);
        const radius = (node.shell === 0 ? 1.5 : 1.1) * p.scale * (0.75 + p.depth * 0.6);

        ctx!.beginPath();
        ctx!.arc(p.x, p.y, radius, 0, Math.PI * 2);
        ctx!.fillStyle = `rgba(255, ${Math.round(200 + p.depth * 45)}, ${Math.round(130 + p.depth * 70)}, ${alpha})`;
        ctx!.fill();
      }

      // Light pulses travelling the web
      for (const pulse of pulses) {
        pulse.t += pulse.speed * (0.5 + energy * 1.6);
        if (pulse.t > 1) {
          pulse.t = 0;
          pulse.edge = Math.floor(Math.random() * edges.length);
        }
        const edge = edges[pulse.edge];
        if (!edge) continue;
        const pa = projected[edge.a];
        const pb = projected[edge.b];
        const x = pa.x + (pb.x - pa.x) * pulse.t;
        const y = pa.y + (pb.y - pa.y) * pulse.t;
        const fade = Math.sin(pulse.t * Math.PI);
        const depth = (pa.depth + pb.depth) / 2;

        const glow = ctx!.createRadialGradient(x, y, 0, x, y, 6);
        glow.addColorStop(0, `rgba(255, 248, 225, ${0.75 * fade * (0.35 + depth)})`);
        glow.addColorStop(0.4, `rgba(255, 185, 90, ${0.4 * fade * (0.35 + depth)})`);
        glow.addColorStop(1, 'rgba(255, 150, 40, 0)');
        ctx!.beginPath();
        ctx!.arc(x, y, 6, 0, Math.PI * 2);
        ctx!.fillStyle = glow;
        ctx!.fill();
      }

      // White-hot core
      const coreRadius = RADIUS * (0.3 + energy * 0.1) * breathe;
      const core = ctx!.createRadialGradient(cx, cy, 0, cx, cy, coreRadius);
      core.addColorStop(0, `rgba(255, 252, 240, ${0.5 + energy * 0.4})`);
      core.addColorStop(0.28, `rgba(255, 205, 130, ${0.34 + energy * 0.3})`);
      core.addColorStop(0.68, `rgba(255, 145, 45, ${0.14 + energy * 0.14})`);
      core.addColorStop(1, 'rgba(255, 130, 30, 0)');
      ctx!.beginPath();
      ctx!.arc(cx, cy, coreRadius, 0, Math.PI * 2);
      ctx!.fillStyle = core;
      ctx!.fill();

      ctx!.globalCompositeOperation = 'source-over';
      frameRef.current = requestAnimationFrame(draw);
    }

    draw();
    return () => cancelAnimationFrame(frameRef.current);
  }, []);

  return (
    <div className="relative flex items-center justify-center" data-testid="jarvis-core">
      <div
        className="absolute rounded-full blur-3xl pointer-events-none"
        style={{
          width: SIZE * 0.8,
          height: SIZE * 0.8,
          background: 'radial-gradient(circle, rgba(255,140,26,0.20) 0%, rgba(255,140,26,0) 70%)',
        }}
      />

      {/* Cyan containment rings frame the gold core, as the Stark HUD does */}
      <svg
        className="absolute pointer-events-none animate-rotate-slow"
        width={SIZE}
        height={SIZE}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
      >
        <circle
          cx={SIZE / 2}
          cy={SIZE / 2}
          r={SIZE * 0.44}
          fill="none"
          stroke="rgba(0, 212, 255, 0.32)"
          strokeWidth="1"
          strokeDasharray="2 10"
        />
        <circle
          cx={SIZE / 2}
          cy={SIZE / 2}
          r={SIZE * 0.395}
          fill="none"
          stroke="rgba(0, 212, 255, 0.22)"
          strokeWidth="1"
          strokeDasharray="34 120"
        />
      </svg>

      <svg
        className="absolute pointer-events-none animate-rotate-reverse"
        width={SIZE}
        height={SIZE}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
      >
        <circle
          cx={SIZE / 2}
          cy={SIZE / 2}
          r={SIZE * 0.36}
          fill="none"
          stroke="rgba(0, 212, 255, 0.16)"
          strokeWidth="1"
          strokeDasharray="60 40"
        />
      </svg>

      <canvas ref={canvasRef} className="relative" />
    </div>
  );
}
