package org.paracue.beta;

import java.io.*;
import java.nio.*;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.*;
import java.util.Arrays;

/** Read only a pinned safetensors file. The signed APK supplies the graph and all offsets. */
final class FaceImport {
  static final String NAME = "pyfeat-v28.onnx";
  static final String URL =
      "https://huggingface.co/py-feat/face_multitask_v2/resolve/d710b6f48edfed379ba422953ee2f123e250e698/face_multitask_v28.safetensors?download=true";
  static final String SOURCE = "face_multitask_v28.safetensors";

  static void install(InputStream weights, InputStream template, File directory) throws Exception {
    if (weights == null) throw new IOException("无法读取模型文件");
    File src = new File(directory, "pyfeat.incoming"), dst = new File(directory, NAME + ".tmp");
    try (DataInputStream spec = new DataInputStream(new BufferedInputStream(template))) {
      int length = spec.readInt();
      byte[] expected = new byte[32], output = new byte[32];
      spec.readFully(expected);
      spec.readFully(output);
      MessageDigest sha = MessageDigest.getInstance("SHA-256");
      byte[] buf = new byte[131072];
      if (directory.getUsableSpace() < length * 2L) throw new IOException("请先腾出 350 MB 空间");
      try (OutputStream f = new FileOutputStream(src)) {
        int remaining = length;
        for (int n; (n = weights.read(buf)) >= 0; ) {
          if ((remaining -= n) < 0) throw new IOException("请选用 " + SOURCE);
          sha.update(buf, 0, n);
          f.write(buf, 0, n);
        }
        if (remaining != 0 || !Arrays.equals(sha.digest(), expected))
          throw new IOException("模型校验失败，请重新下载 " + SOURCE);
      }
      try (RandomAccessFile f = new RandomAccessFile(src, "r");
          FileOutputStream os = new FileOutputStream(dst);
          DataOutputStream out =
              new DataOutputStream(
                  new BufferedOutputStream(new DigestOutputStream(os, sha), buf.length))) {
        byte[] matrix = new byte[0];
        while (true) {
          int literals = spec.readInt();
          while (literals > 0) {
            int n = Math.min(buf.length, literals);
            spec.readFully(buf, 0, n);
            out.write(buf, 0, n);
            literals -= n;
          }
          int off = spec.readInt();
          if (off == 0) break;
          int bytes = spec.readInt(), cols = spec.readInt();
          f.seek(off);
          if (cols == 0) {
            while (bytes > 0) {
              int n = Math.min(buf.length, bytes);
              f.readFully(buf, 0, n);
              out.write(buf, 0, n);
              bytes -= n;
            }
          } else {
            // Input and output both use big-endian integer reads/writes so each float's bytes stay
            // intact.
            if (matrix.length < bytes) matrix = new byte[bytes];
            f.readFully(matrix, 0, bytes);
            IntBuffer srcData = ByteBuffer.wrap(matrix).asIntBuffer();
            int rows = bytes / 4 / cols;
            for (int col = 0; col < cols; col++)
              for (int row = 0; row < rows; row++) out.writeInt(srcData.get(row * cols + col));
          }
        }
        out.flush();
        os.getFD().sync();
      }
      if (!Arrays.equals(sha.digest(), output)) throw new IOException("模型转换失败，请重新导入");
      Files.move(
          dst.toPath(),
          new File(directory, NAME).toPath(),
          StandardCopyOption.ATOMIC_MOVE,
          StandardCopyOption.REPLACE_EXISTING);
    } finally {
      src.delete();
      dst.delete();
    }
  }
}
