import { useEffect } from 'react';
import { useJarvisStore, type AgentTask } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';

export function AgentPanel() {
  const tasks = useJarvisStore((s) => s.agentTasks);
  const setTasks = useJarvisStore((s) => s.setAgentTasks);
  const API = orchestratorHttp();

  useEffect(() => {
    // Initial paint; subsequent updates arrive via WebSocket `agent_tasks`.
    let cancelled = false;
    void (async () => {
      try {
        const response = await fetch(`${API}/api/agents/tasks?limit=6`);
        if (!response.ok || cancelled) return;
        const body = await response.json();
        setTasks((body.tasks || []) as AgentTask[]);
      } catch {
        /* WS will fill in once orchestrator is up */
      }
    })();
    return () => { cancelled = true; };
  }, [API, setTasks]);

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
