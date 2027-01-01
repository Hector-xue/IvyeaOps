import fs from 'node:fs'
import path from 'node:path'
import {randomUUID} from 'node:crypto'

// OS-protected storage is mandatory. Never fall back to a plaintext JSON file.
export class Vault {
  constructor(directory, codec) {
    this.file = path.join(directory,'desktop-v1.bin')
    this.codec = codec
    if (!codec.isEncryptionAvailable() || process.platform==='linux' && codec.getSelectedStorageBackend?.() === 'basic_text')
      throw new Error('系统未提供安全凭据存储，请解锁系统密钥库')
    fs.mkdirSync(directory,{recursive:true,mode:0o700})
    this.data = {v:1,sites:[],devices:[]}
    if (fs.existsSync(this.file)) {
      this.data=JSON.parse(codec.decryptString(fs.readFileSync(this.file)))
      if (this.data.v!==1 || !Array.isArray(this.data.sites) || !Array.isArray(this.data.devices))
        throw new Error('本机资料版本不兼容，未覆盖原文件')
    }
  }
  update(change) {
    const next=structuredClone(this.data)
    change(next)
    const buf = this.codec.encryptString(JSON.stringify(next))
    const tmp=this.file+'.'+randomUUID()+'.tmp'
    try {
      fs.writeFileSync(tmp,buf,{mode:0o600,flag:'wx',flush:true})
      fs.renameSync(tmp,this.file)
      this.data=next
    } finally { if (fs.existsSync(tmp)) fs.unlinkSync(tmp) }
  }
}
