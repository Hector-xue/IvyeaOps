// The stock harness falls through to {} on /api/agents/*.
// Match server/app/tests/test_agents_p0.py empty project and onboarding contracts.
// Only this page's three GETs are overridden after the harness installs its fetch adapter.
if (new URLSearchParams(location.search).get('r') === '/agents') {
  let installed = window.fetch;
  const replies = new Map([
    ['/api/agents/user/onboarding-status', {success: true, hasCompletedOnboarding: true}],
    ['/api/agents/projects', []],
    ['/api/agents/providers/overview', {success: true, data: {agents: [
      {id: 'codex', name: 'Codex', desc: '', installed: false, ready: false,
       version: '', account: '', model: '', problem: '离线样例，未安装', fix: 'install', fix_link: ''}
    ]}}]
  ]);
  window.__qaAgentsReads = [];
  Object.defineProperty(window, 'fetch', {
    configurable: true,
    get() { return installed; },
    set(handler) {
      installed = function(input, options) {
        const path = new URL(input instanceof Request ? input.url : input, location.origin);
        if (path.origin === location.origin && replies.has(path.pathname) &&
            (options?.method || input?.method || 'GET').toUpperCase() === 'GET') {
          window.__qaAgentsReads.push(path.pathname);
          return Promise.resolve(Response.json(replies.get(path.pathname)));
        }
        return handler.call(window, input, options);
      };
    }
  });
}
