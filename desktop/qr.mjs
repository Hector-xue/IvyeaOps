import qr from 'qrcode-generator'

// PairingImage uses this exact pixel grid when moving between displays.
export function encode(code){
  const image=qr(0,'M')
  image.addData(code)
  image.make()
  return image.createDataURL(6,24)
}
