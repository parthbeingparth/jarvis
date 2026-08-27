import { test, expect } from '@playwright/test';

const API = 'http://127.0.0.1:8766';

test.describe('JARVIS Orchestrator API', () => {
  test('health endpoint returns status', async ({ request }) => {
    const resp = await request.get(`${API}/api/health`);
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(data).toHaveProperty('orchestrator_status', 'online');
    expect(data).toHaveProperty('cpu_percent');
  });

  test('boot sequence returns messages', async ({ request }) => {
    const resp = await request.get(`${API}/api/boot`);
    const data = await resp.json();
    expect(data.messages).toBeInstanceOf(Array);
    expect(data.messages.length).toBeGreaterThan(0);
  });

  test('weather tool via chat API', async ({ request }) => {
    const resp = await request.post(`${API}/api/chat`, {
      data: { message: "What's the weather in London?" },
    });
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(data.response.toLowerCase()).toContain('london');
    expect(data.tool_used).toBe(true);
  });

  test('onboarding flow', async ({ request }) => {
    const originalResponse = await request.get(`${API}/api/config`);
    const original = await originalResponse.json();
    try {
      const greeting = await request.get(`${API}/api/onboarding/greeting`);
      expect(greeting.ok()).toBeTruthy();

      const onboard = await request.post(`${API}/api/onboarding`, {
        data: { user_name: 'TestUser' },
      });
      expect(onboard.ok()).toBeTruthy();
      const data = await onboard.json();
      expect(data.greeting).toContain('TestUser');
    } finally {
      await request.post(`${API}/api/config`, {
        data: {
          user_name: original.user_name,
          model: original.model,
          onboarding_complete: original.onboarding_complete,
        },
      });
    }
  });

  test('agent registry lists agents', async ({ request }) => {
    const resp = await request.get(`${API}/api/agents/`);
    const data = await resp.json();
    expect(data.agents).toBeInstanceOf(Array);
    expect(data.agents.some((a: { id: string }) => a.id === 'weather')).toBe(true);
  });

  test('auto-heal diagnostics', async ({ request }) => {
    const resp = await request.get(`${API}/api/system/diagnostics`);
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(data).toHaveProperty('healthy');
    expect(data).toHaveProperty('issues');
  });

  test('oauth providers report configuration state', async ({ request }) => {
    const resp = await request.get(`${API}/api/integrations/providers`);
    const data = await resp.json();
    expect(data.providers.some((p: { id: string }) => p.id === 'gmail')).toBe(true);
    expect(['needs_configuration', 'ready', 'connected']).toContain(data.providers[0].status);
  });

  test('wake word service reports its lifecycle', async ({ request }) => {
    const resp = await request.get(`${API}/api/wake/status`);
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(data).toHaveProperty('wake_word');
    expect(data).toHaveProperty('running');
  });

  test('persistent agent queue completes a weather task', async ({ request }) => {
    const queued = await request.post(`${API}/api/agents/weather/run`, {
      data: { input: { city: 'London' }, background: true },
    });
    expect(queued.ok()).toBeTruthy();
    const { task_id: taskId } = await queued.json();

    let task: { status: string; result?: { location?: string } } | undefined;
    for (let attempt = 0; attempt < 30; attempt += 1) {
      const response = await request.get(`${API}/api/agents/tasks/${taskId}`);
      task = await response.json();
      if (['completed', 'failed'].includes(task!.status)) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    expect(task?.status).toBe('completed');
    expect(task?.result?.location?.toLowerCase()).toContain('london');
  });
});
