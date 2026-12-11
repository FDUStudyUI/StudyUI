/** Browser-only form for ZCode MCP configuration and native connection controls. */
export function registerKernelMcpPanel({ ctx, react, h, requestJson }) {
  const inputStyle = {
    width: '100%',
    padding: '8px 10px',
    border: '1px solid #8886',
    borderRadius: 6,
    background: 'transparent',
    color: 'inherit',
    boxSizing: 'border-box',
  };
  function Panel() {
    const [rows, setRows] = react.useState([]),
      [builtins, setBuiltins] = react.useState([]);
    const [sessions, setSessions] = react.useState([]),
      [sessionId, setSessionId] = react.useState('');
    const [connections, setConnections] = react.useState({}),
      [message, setMessage] = react.useState('正在读取…');
    const [busy, setBusy] = react.useState(false);
    const request = (path, body, method = 'POST') =>
      requestJson(path, {
        method,
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
      });
    const load = async () => {
      const data = await requestJson('/studyui/mcp/config');
      setRows(Object.entries(data.servers).map(([name, config]) => ({ name, ...config })));
      setBuiltins(data.builtins);
      setSessions(data.sessions);
      setMessage('');
    };
    react.useEffect(() => {
      load().catch((error) => setMessage(error.message));
    }, []);
    react.useEffect(() => {
      if (!sessionId) {
        setConnections({});
        return;
      }
      requestJson(`/studyui/mcp/status?sessionId=${encodeURIComponent(sessionId)}`)
        .then((data) => setConnections(data.servers))
        .catch((error) => setMessage(error.message));
    }, [sessionId]);
    const change = (index, field, value) =>
      setRows((items) => items.map((item, i) => (i === index ? { ...item, [field]: value } : item)));
    const field = (index, key, label, type = 'text') =>
      h(
        'label',
        { key, style: { display: 'grid', gap: 5, marginBottom: 10 } },
        label,
        h('input', {
          type,
          style: inputStyle,
          value: rows[index][key] ?? '',
          onChange: (event) =>
            change(index, key, type === 'number' ? Number(event.target.value) : event.target.value),
        }),
      );
    const pairs = (index, key, label) => {
      const entries = Object.entries(rows[index][key] || {});
      const set = (position, part, value) => {
        const next = entries.map((pair, i) =>
          i === position ? pair.map((item, j) => (j === part ? value : item)) : pair,
        );
        change(index, key, Object.fromEntries(next));
      };
      return h(
        'fieldset',
        { style: { border: '1px solid #8884', margin: '10px 0' } },
        h('legend', null, label),
        ...entries.map(([name, value], position) =>
          h(
            'div',
            { key: position, style: { display: 'flex', gap: 6, marginBottom: 6 } },
            h('input', {
              'aria-label': `${label}名称`,
              value: name,
              placeholder: '名称',
              style: inputStyle,
              onChange: (e) => set(position, 0, e.target.value),
            }),
            h('input', {
              'aria-label': `${label}值`,
              type: 'password',
              autoComplete: 'new-password',
              value,
              placeholder: '值',
              style: inputStyle,
              onChange: (e) => set(position, 1, e.target.value),
            }),
            h(
              'button',
              {
                type: 'button',
                onClick: () =>
                  change(index, key, Object.fromEntries(entries.filter((_, i) => i !== position))),
              },
              '删除',
            ),
          ),
        ),
        h(
          'button',
          { type: 'button', onClick: () => change(index, key, { ...rows[index][key], '': '' }) },
          `添加${label}`,
        ),
      );
    };
    const perform = async (action) => {
      setBusy(true);
      setMessage('处理中…');
      try {
        await action();
      } catch (error) {
        setMessage(error.message);
      } finally {
        setBusy(false);
      }
    };
    const save = () =>
      perform(async () => {
        const names = rows.map((row) => row.name.trim());
        if (new Set(names).size !== names.length) throw new Error('服务名称不能重复。');
        const servers = Object.fromEntries(rows.map(({ name, ...config }) => [name.trim(), config]));
        await request('/studyui/mcp/config', { servers }, 'PUT');
        setMessage('已保存。新建会话使用新配置；现有会话继续使用创建时的配置。');
      });
    const probe = (row) =>
      perform(async () => {
        const { name, ...config } = row;
        const result = await request('/studyui/mcp/probe', { name, config });
        setMessage(
          result.ok
            ? `连接成功：${result.tools.length} 个工具。${result.tools.map((tool) => tool.name).join('、')}`
            : `连接失败：${result.status.error || result.status.status}`,
        );
      });
    const operate = (name, action) =>
      perform(async () => {
        const result = await request('/studyui/mcp/control', { sessionId, name, action });
        setConnections(result.servers);
        setMessage('已更新当前会话的连接。');
      });
    return h(
      'section',
      { style: { maxWidth: 800, padding: 24, margin: '0 auto' } },
      h('h2', null, 'MCP 工具服务'),
      h('p', null, '通过本地命令或网络地址连接工具。参数逐项填写，无需编写 JSON。'),
      h('p', null, `内置材料服务：${builtins.join('、') || '无'}`),
      ...rows.map((row, index) =>
        h(
          'fieldset',
          {
            key: index,
            style: { padding: 16, border: '1px solid #8886', borderRadius: 8, marginBottom: 16 },
          },
          h('legend', null, row.name || `服务 ${index + 1}`),
          field(index, 'name', '服务名称'),
          h(
            'label',
            null,
            '连接方式 ',
            h(
              'select',
              { value: row.type, onChange: (e) => change(index, 'type', e.target.value) },
              h('option', { value: 'stdio' }, '本地命令（stdio）'),
              h('option', { value: 'http' }, 'HTTP'),
              h('option', { value: 'sse' }, 'SSE'),
            ),
          ),
          row.type === 'stdio'
            ? h(
                react.Fragment,
                null,
                field(index, 'command', '启动命令'),
                h(
                  'label',
                  { style: { display: 'grid', gap: 5, marginBottom: 10 } },
                  '启动参数（每行一项）',
                  h('textarea', {
                    value: (row.args || []).join('\n'),
                    rows: 3,
                    style: inputStyle,
                    onChange: (e) => change(index, 'args', e.target.value.split('\n').filter(Boolean)),
                  }),
                ),
                field(index, 'cwd', '工作目录（可留空）'),
                pairs(index, 'env', '环境变量'),
              )
            : h(
                react.Fragment,
                null,
                field(index, 'url', '服务地址', 'url'),
                pairs(index, 'headers', '请求头'),
              ),
          field(index, 'timeoutMs', '调用超时（毫秒）', 'number'),
          h(
            'label',
            null,
            h('input', {
              type: 'checkbox',
              checked: row.enabled !== false,
              onChange: (e) => change(index, 'enabled', e.target.checked),
            }),
            '启用',
          ),
          h(
            'button',
            { type: 'button', disabled: busy, onClick: () => probe(row), style: { marginLeft: 12 } },
            '测试连接',
          ),
          h(
            'button',
            {
              type: 'button',
              disabled: busy,
              onClick: () => setRows((items) => items.filter((_, i) => i !== index)),
              style: { marginLeft: 12 },
            },
            '移除',
          ),
        ),
      ),
      h(
        'button',
        {
          type: 'button',
          onClick: () =>
            setRows((items) => [
              ...items,
              { name: '', type: 'stdio', command: '', args: [], env: {}, enabled: true, timeoutMs: 30000 },
            ]),
        },
        '添加服务',
      ),
      h('button', { type: 'button', disabled: busy, onClick: save, style: { marginLeft: 12 } }, '保存配置'),
      h('h3', null, '会话连接'),
      h(
        'select',
        { value: sessionId, onChange: (e) => setSessionId(e.target.value), 'aria-label': '选择会话' },
        h('option', { value: '' }, '选择要管理的会话'),
        ...sessions.map((session) =>
          h('option', { key: session.id, value: session.id }, session.title || session.id),
        ),
      ),
      ...Object.entries(connections).map(([name, info]) =>
        h(
          'div',
          { key: name, style: { marginTop: 10 } },
          h('strong', null, name),
          ` · ${info.status} · ${info.toolCount ?? 0} 个工具 `,
          ...[
            ['connect', '连接'],
            ['disconnect', '断开'],
            ['restart', '重新连接'],
          ].map(([action, label]) =>
            h(
              'button',
              {
                key: action,
                type: 'button',
                disabled: busy,
                onClick: () => operate(name, action),
                style: { marginLeft: 6 },
              },
              label,
            ),
          ),
          info.error ? h('p', null, info.error) : null,
        ),
      ),
      h(
        'p',
        {
          role: 'status',
          'aria-live': 'polite',
          style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' },
        },
        message,
      ),
    );
  }
  ctx.slots.inject('settings.section', () =>
    ctx.slots.register(
      { name: 'settings.section', id: 'zcode-mcp', order: 20, label: () => 'MCP 工具' },
      Panel,
    ),
  );
}
