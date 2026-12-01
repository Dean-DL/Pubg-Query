export async function decodeTxtFile(file) {
  if (!file) throw new Error('请选择 TXT 名单文件');
  if (!/\.txt$/i.test(file.name)) throw new Error('请选择 .txt 文件');
  if (file.size > 1024 * 1024) throw new Error('文件不能超过 1 MB，请拆分后导入');
  const bytes = new Uint8Array(await file.arrayBuffer());
  let encoding = 'UTF-8';
  let text;
  if (bytes[0] === 0xff && bytes[1] === 0xfe) {
    encoding = 'UTF-16 LE';
    text = new TextDecoder('utf-16le', { fatal: true }).decode(bytes);
  } else if (bytes[0] === 0xfe && bytes[1] === 0xff) {
    encoding = 'UTF-16 BE';
    text = new TextDecoder('utf-16be', { fatal: true }).decode(bytes);
  } else {
    try {
      text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    } catch {
      encoding = 'GB18030';
      text = new TextDecoder('gb18030', { fatal: true }).decode(bytes);
    }
  }
  if (!text.trim()) throw new Error('文件内容为空，请选择包含游戏 ID 的名单');
  return { text, encoding, filename: file.name };
}
