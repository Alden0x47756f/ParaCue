package org.paracue.beta;

import java.io.*;
import java.nio.file.*;
import java.util.*;

public final class FaceImportTest {
  public static void main(String[] args) throws Exception {
    File directory = new File(args[0]);
    File spec = new File("out/android/models/face.graph");
    try (InputStream weights = new FileInputStream("models/" + FaceImport.SOURCE);
        InputStream template = new FileInputStream(spec)) {
      FaceImport.install(weights, template, directory);
    }
    Path target = directory.toPath().resolve(FaceImport.NAME);
    long size = Files.size(target);
    for (InputStream bad :
        Arrays.asList(
            new ByteArrayInputStream(new byte[200]),
            new FileInputStream("models/" + FaceImport.SOURCE) {
              public int read(byte[] buf) throws IOException {
                int n = super.read(buf);
                if (n > 0) buf[0] ^= 1;
                return n;
              }
            })) {
      try (InputStream source = bad;
          InputStream template = new FileInputStream(spec)) {
        FaceImport.install(source, template, directory);
        throw new AssertionError("Invalid file accepted");
      } catch (IOException expected) {
        if (Files.size(target) != size || !expected.getMessage().contains("校验")) throw expected;
      }
    }
    System.out.println("Valid, truncated and corrupt checkpoints tested");
  }
}
