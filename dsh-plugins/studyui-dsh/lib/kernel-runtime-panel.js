/** Form inputs for supported native ZCode runtime controls. */
export function registerKernelRuntimePanel({ ctx, react, h, requestJson }) {
  const style = {
    display: 'block',
    width: '100%',
    padding: 8,
    marginTop: 6,
    border: '1px solid #8886',
    borderRadius: 6,
    background: 'transparent',
    color: 'inherit',
  };
  function Panel() {
    const [value, setValue] = react.useState(null),
      [busy, setBusy] = react.useState(false),
      [message, setMessage] = react.useState('正在读取…');
    react.useEffect(() => {
      requestJson('/studyui/runtime-settings')
        .then((data) => {
          setValue(data.settings);
          setMessage('');
        })
        .catch((error) => setMessage(error.message));
    }, []);
    const change = (key, next) => setValue((previous) => ({ ...previous, [key]: next }));
    const number = (key, label, hint) =>
      h(
        'label',
        { key, style: { display: 'block', marginBottom: 16 } },
        label,
        h('input', {
          type: 'number',
          min: 1,
          step: 1,
          value: value[key] ?? '',
          placeholder: '使用 ZCode 默认值',
          style,
          onChange: (event) => change(key, event.target.value === '' ? null : Number(event.target.value)),
        }),
        h('small', null, hint),
      );
    const choice = (key, label, choices) =>
      h(
        'label',
        { key, style: { display: 'block', marginBottom: 16 } },
        label,
        h(
          'select',
          { value: value[key], style, onChange: (event) => change(key, event.target.value) },
          ...choices.map(([id, text]) => h('option', { key: id, value: id }, text)),
        ),
      );
    const save = async () => {
      setBusy(true);
      try {
        const result = await requestJson('/studyui/runtime-settings', {
          method: 'PUT',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(value),
        });
        setValue(result.settings);
        setMessage('已保存。新建会话使用新设置；已打开的会话保持当前执行配置。');
      } catch (error) {
        setMessage(error.message);
      } finally {
        setBusy(false);
      }
    };
    return h(
      'section',
      { style: { maxWidth: 720, margin: '0 auto', padding: 24 } },
      h('h2', null, '执行设置'),
      h('p', null, '调整原生执行器的步数、工具并发和 Shell 超时。参数保存在本地。'),
      value &&
        h(
          'fieldset',
          { disabled: busy, style: { border: 0, padding: 0 } },
          number(
            'maxTurns',
            '单次任务最大执行步数',
            '留空使用内核默认值。达到上限时，任务报告真实停止原因。',
          ),
          number('toolConcurrency', '并行工具数量', '留空使用内核默认值。只对可以并行的工具调用生效。'),
          number('defaultShellTimeoutSeconds', 'Shell 默认超时（秒）', '工具没有指定超时时使用此值。'),
          number('maxShellTimeoutSeconds', 'Shell 最大超时（秒）', '工具请求的超时不会超过此值。'),
          choice('streamingToolExecution', '模型输出期间启动只读工具', [
            ['inherit', '使用 ZCode 默认值'],
            ['off', '等待模型输出结束'],
            ['readOnly', '允许只读工具提前执行'],
          ]),
          choice('targetCompletionVerification', '目标完成验证', [
            ['inherit', '使用 ZCode 默认值'],
            ['on', '启用'],
            ['off', '关闭'],
          ]),
          h('button', { type: 'button', disabled: busy, onClick: save }, busy ? '正在保存…' : '保存执行设置'),
        ),
      h('p', { role: 'status' }, message),
    );
  }
  ctx.slots.inject('settings.section', () =>
    ctx.slots.register(
      { name: 'settings.section', id: 'zcode-runtime', order: 25, label: () => '执行设置' },
      Panel,
    ),
  );
}
