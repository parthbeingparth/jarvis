import { useEffect, useState } from 'react';
import { orchestratorHttp } from '../lib/api';

interface AgentTask {
  id: string;
  agent_id: string;
  status: string;
  error?: string | null;
}

export function AgentPanel() {
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const API = orchestratorHttp();

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const response = await fetch(`${API}/api/agents/tasks?limit=6`);
        if (!response.ok || cancelled) return;
        const body = await response.json();
        setTasks((body.tasks || []) as AgentTask[]);
      } catch {
        // orchestrator may still be warming
      }
    };
    void load();
    const interval = window.setInterval(load, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [API]);

  if (!tasks.length) return null;

  return (
    <div
      className="absolute bottom-24 left-14 z-20 w-52 hud-block border border-jarvis-cyan/20 p-3"
      data-testid="agent-panel"
    >
      <p className="font-orbitron text-[10px] tracking-[0.2em] text-jarvis-cyan mb-2">
        AGENT TASKS
      </p>
      <ul className="space-y-1">
        {tasks.slice(0, 5).map((task) => (
          <li key={task.id} className="font-mono text-[10px] text-jarvis-bright/80 truncate">
            {task.agent_id} · {task.status}
          </li>
        ))}
      </ul>
    </div>
  );
}
