import { useState } from 'react';
import { createPortal } from 'react-dom';

// 用宿主的目录选择器而不是 agents 自己那个 Tailwind 的：这个弹窗经 createPortal 挂到 body 上，
// 在 agents 子树（Tailwind 作用域限定在 #ccui-root 里）之外，子树的样式到不了这里。
import FolderPicker from '../../../components/console/FolderPicker';
import { api } from '../../utils/api';

type Props = {
  onClose: () => void;
  onProjectCreated?: (project?: Record<string, unknown>) => void;
};

function message(body: any): string {
  for (const v of [body?.detail, body?.error, body?.message]) {
    if (typeof v === 'string' && v) return v;
    if (typeof v?.message === 'string') return v.message;
  }
  return '添加失败';
}

/**
 * 添加文件夹：挑一个就进去。
 * 以前是三步向导，中间还问 GitHub 地址和令牌 —— 那条路后端早就停用了，填完必报错。
 */
export default function AddFolder({ onClose, onProjectCreated }: Props) {
  const [err, setErr] = useState('');

  const pick = async (path: string) => {
    setErr('');
    try {
      const res = await api.createProject({ path });
      const body = await res.json().catch(() => ({}));
      if (res.status === 409) { onProjectCreated?.({ fullPath: path }); onClose(); return; }   // 已经加过：直接打开那个
      if (!res.ok) { setErr(message(body)); return; }
      onProjectCreated?.(body.project);
      onClose();
    } catch (e) {
      setErr(`添加失败：${e instanceof Error ? e.message : '请求没发出去'}`);
    }
  };

  return createPortal(
    <>
      <FolderPicker title="添加文件夹" onPick={(p) => void pick(p)} onClose={onClose} />
      {err && <div role="alert" className="dsx-notice bad" style={{ position: 'fixed', left: '50%', bottom: 24, transform: 'translateX(-50%)', zIndex: 10001, maxWidth: 'min(520px, 92vw)' }}>{err}</div>}
    </>,
    document.body,
  );
}
