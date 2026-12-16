// se-signer: Secure Enclave の P-256 鍵で ES256 の署名をする小さな CLI（gsec reader 用）。
// 秘密鍵は Secure Enclave から出ない。ファイルに置くのは dataRepresentation（この Mac の Secure Enclave でしか開けない鍵の参照）だけ。
//   se-signer init <blob>                     鍵を作り、参照を <blob> に置く（既存・シンボリックリンクは拒否。
//                                             フォルダは本人所有 0700・ファイル 0600。拒否判定は鍵生成前に行う）
//   se-signer jwk <blob>                      公開鍵を JWKS で出力（kty・crv・x・y・alg・use・kid。kid は RFC 7638 thumbprint）
//   se-signer sign <blob> <iss> <sub> <aud>   標準入力の JWT 署名入力（header.payload）に ES256 で署名し、base64url の r||s を出力。
//                                             形が違うもの（alg != ES256、iss・sub・aud 不一致、exp - iat > 120 秒、
//                                             iat が現在時刻から ±60 秒超）には署名しない
// 終了コード: 0 成功、1 その他失敗、2 使い方の誤り、3 鍵を開けない・Secure Enclave を使えない
// ビルド: gsec reader build
import CryptoKit
import Darwin
import Foundation
import Security

let maxSigningInput = 8192
let maxBlobBytes = 65536
let maxJwtLifetime = 120
let maxClockSkew = 60
let emptyBlobHint = "中身が 0 バイト（作成途中で中断）。空のファイルを削除して gsec reader init で作り直す"

func fail(_ message: String, code: Int32 = 1) -> Never {
  FileHandle.standardError.write(Data("se-signer: \(message)\n".utf8))
  exit(code)
}

func failKeyUnusable(_ message: String) -> Never { fail(message, code: 3) }

func base64url(_ data: Data) -> String {
  data.base64EncodedString()
    .replacingOccurrences(of: "+", with: "-")
    .replacingOccurrences(of: "/", with: "_")
    .replacingOccurrences(of: "=", with: "")
}

func base64urlDecode(_ text: Substring) -> Data? {
  var s = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
  s += String(repeating: "=", count: (4 - s.count % 4) % 4)
  return Data(base64Encoded: s)
}

func verifyParentDir(_ path: String, unusableOnError: Bool) {
  let dir = URL(fileURLWithPath: path).deletingLastPathComponent().path
  var st = stat()
  guard lstat(dir, &st) == 0, st.st_mode & S_IFMT == S_IFDIR else {
    let msg = "フォルダがシンボリックリンクか、フォルダではない: \(dir)"
    unusableOnError ? failKeyUnusable(msg) : fail(msg)
  }
  guard st.st_uid == getuid() else {
    let msg = "フォルダが本人所有ではない: \(dir)"
    unusableOnError ? failKeyUnusable(msg) : fail(msg)
  }
  guard st.st_mode & 0o777 == 0o700 else {
    let msg = "フォルダの権限が 0700 ではない: \(dir)"
    unusableOnError ? failKeyUnusable(msg) : fail(msg)
  }
}

func loadKey(_ path: String) -> SecureEnclave.P256.Signing.PrivateKey {
  guard SecureEnclave.isAvailable else { failKeyUnusable("この Mac では Secure Enclave を使えない") }
  verifyParentDir(path, unusableOnError: true)
  let fd = open(path, O_RDONLY | O_NOFOLLOW)
  if fd < 0 {
    if errno == ELOOP {
      failKeyUnusable("鍵の参照がシンボリックリンクのため拒否: \(path)")
    }
    failKeyUnusable("鍵の参照を読めない: \(path)")
  }
  defer { close(fd) }
  var st = stat()
  guard fstat(fd, &st) == 0 else {
    failKeyUnusable("鍵の参照の状態を確認できない: \(path)")
  }
  guard st.st_mode & S_IFMT == S_IFREG else {
    failKeyUnusable("鍵の参照が通常ファイルではない: \(path)")
  }
  guard st.st_uid == getuid() else {
    failKeyUnusable("鍵の参照が本人所有ではない: \(path)")
  }
  guard st.st_mode & 0o777 == 0o600 else {
    failKeyUnusable("鍵の参照の権限が 0600 ではない: \(path)")
  }
  if st.st_size == 0 {
    failKeyUnusable("鍵の参照の\(emptyBlobHint): \(path)")
  }
  if st.st_size > Int64(maxBlobBytes) {
    failKeyUnusable("鍵の参照が大きすぎる: \(path)")
  }
  let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
  let data = handle.readData(ofLength: maxBlobBytes + 1)
  if data.isEmpty { failKeyUnusable("鍵の参照の\(emptyBlobHint): \(path)") }
  if data.count > maxBlobBytes { failKeyUnusable("鍵の参照が大きすぎる: \(path)") }
  do {
    return try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: data)
  } catch {
    failKeyUnusable("Secure Enclave の鍵を開けない（ほかの Mac の鍵か、破損、または再起動後未ログイン）: \(path)")
  }
}

// 拒否条件はすべて Secure Enclave 鍵生成前に判定する
func initKey(_ path: String) {
  let dir = URL(fileURLWithPath: path).deletingLastPathComponent().path
  do {
    try FileManager.default.createDirectory(
      atPath: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
  } catch {
    fail("フォルダを作れない: \(dir)")
  }
  // シンボリックリンクのフォルダは拒否（lstat）。本人所有なら 0700 に揃える
  var st = stat()
  guard lstat(dir, &st) == 0, st.st_mode & S_IFMT == S_IFDIR else {
    fail("フォルダがシンボリックリンクか、フォルダではない: \(dir)")
  }
  guard st.st_uid == getuid() else { fail("フォルダが本人所有ではない: \(dir)") }
  guard chmod(dir, 0o700) == 0, lstat(dir, &st) == 0, st.st_mode & 0o777 == 0o700 else {
    fail("フォルダを 0700 にできない: \(dir)")
  }
  // 既存ファイルは上書きしない。O_EXCL | O_NOFOLLOW で検証と作成を原子的に行う
  let fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
  if fd < 0 {
    if errno == EEXIST {
      var existing = stat()
      if lstat(path, &existing) == 0, existing.st_mode & S_IFMT == S_IFLNK {
        fail("シンボリックリンクがある。拒否する: \(path)")
      }
      if lstat(path, &existing) == 0, existing.st_mode & S_IFMT == S_IFREG, existing.st_size == 0 {
        fail("既に存在し、\(emptyBlobHint): \(path)")
      }
      fail("既に存在する。上書きしない: \(path)")
    }
    fail("作れない: \(path)")
  }
  func abandon(_ message: String, code: Int32 = 1) -> Never {
    close(fd)
    unlink(path)
    fail(message, code: code)
  }
  guard SecureEnclave.isAvailable else { abandon("この Mac では Secure Enclave を使えない", code: 3) }
  // 再起動後、一度ログインすれば画面ロック中も使用可能。この Mac の外へは持ち出せない
  guard
    let access = SecAccessControlCreateWithFlags(
      nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly, .privateKeyUsage, nil)
  else { abandon("鍵のアクセス制御を作成できない") }
  guard let key = try? SecureEnclave.P256.Signing.PrivateKey(accessControl: access) else {
    abandon("Secure Enclave に鍵を作れない")
  }
  let blob = key.dataRepresentation
  let written = blob.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) }
  if written != blob.count || fsync(fd) != 0 { abandon("書き込めない: \(path)") }
  close(fd)
  FileHandle.standardError.write(Data("se-signer: 作成完了: \(path)\n".utf8))
}

func printJwks(_ path: String) {
  let raw = loadKey(path).publicKey.rawRepresentation  // x || y（各 32 バイト）
  let x = base64url(raw.prefix(32))
  let y = base64url(raw.suffix(32))
  // RFC 7638: 必須メンバーを辞書順に並べ、空白なし JSON の SHA-256
  let canonical = "{\"crv\":\"P-256\",\"kty\":\"EC\",\"x\":\"\(x)\",\"y\":\"\(y)\"}"
  let kid = base64url(Data(SHA256.hash(data: Data(canonical.utf8))))
  print(
    "{\"keys\":[{\"kty\":\"EC\",\"crv\":\"P-256\",\"x\":\"\(x)\",\"y\":\"\(y)\",\"alg\":\"ES256\",\"use\":\"sig\",\"kid\":\"\(kid)\"}]}"
  )
}

func jsonObject(_ part: Substring) -> [String: Any]? {
  guard let data = base64urlDecode(part) else { return nil }
  return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
}

// 誤用防止のための形状検証（同一 OS ユーザーのプロセスは blob を直接読めるため隔離境界ではない）
func checkJwtShape(_ input: Data, iss: String, sub: String, aud: String) {
  guard let text = String(data: input, encoding: .ascii) else { fail("JWT の形式ではない") }
  let parts = text.split(separator: ".", omittingEmptySubsequences: false)
  guard parts.count == 2, let header = jsonObject(parts[0]), let claims = jsonObject(parts[1]) else {
    fail("JWT の署名入力（header.payload）ではない")
  }
  guard header["alg"] as? String == "ES256" else { fail("header の alg が ES256 ではない") }
  guard claims["iss"] as? String == iss, claims["sub"] as? String == sub, claims["aud"] as? String == aud else {
    fail("iss・sub・aud が設定と一致しない")
  }
  // 極端な値によるオーバーフローを防ぐため範囲を制限（1970 年〜約 3.5 万年）
  guard let iat = claims["iat"] as? Int, let exp = claims["exp"] as? Int,
    (0...(1 << 40)).contains(iat), (0...(1 << 40)).contains(exp)
  else { fail("iat・exp が秒の整数ではない") }
  guard exp > iat, exp - iat <= maxJwtLifetime else { fail("exp - iat が 1〜\(maxJwtLifetime) 秒の範囲外") }
  guard abs(iat - Int(Date().timeIntervalSince1970)) <= maxClockSkew else {
    fail("iat が現在時刻から ±\(maxClockSkew) 秒の範囲外")
  }
}

func sign(_ path: String, iss: String, sub: String, aud: String) {
  let input = FileHandle.standardInput.readData(ofLength: maxSigningInput + 1)
  if input.count > maxSigningInput { fail("署名対象が大きすぎる") }
  checkJwtShape(input, iss: iss, sub: sub, aud: aud)
  let key = loadKey(path)
  guard let signature = try? key.signature(for: input) else { failKeyUnusable("Secure Enclave で署名できない") }
  print(base64url(signature.rawRepresentation))
}

let usage = "使い方: se-signer init <blob> | jwk <blob> | sign <blob> <iss> <sub> <aud>"
let args = CommandLine.arguments
switch (args.count, args.count > 1 ? args[1] : "") {
case (3, "init"): initKey(args[2])
case (3, "jwk"): printJwks(args[2])
case (6, "sign"): sign(args[2], iss: args[3], sub: args[4], aud: args[5])
default: fail(usage, code: 2)
}
