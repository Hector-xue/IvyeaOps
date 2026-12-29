// 仅用于外观、布局和来源偏好。草稿与登录身份不得经这里读写。
export function readPreference(key: string): string | null {
  try { return localStorage.getItem(key); }
  catch { return null; }
}

export function writePreference(key: string, value: string) {
  try { localStorage.setItem(key, value); }
  catch { /* 隐私模式或存储已满时，保留本次界面的选择。 */ }
}
