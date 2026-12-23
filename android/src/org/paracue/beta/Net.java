package org.paracue.beta;

import ai.onnxruntime.*;
import java.nio.*;
import java.util.*;

/** Shared callable for the portable JVM tests and the Android provider manager. */
class Net implements AutoCloseable {
  OrtSession session;

  Net(OrtSession s) {
    session = s;
  }

  static OrtSession.SessionOptions options(int threads) throws OrtException {
    OrtSession.SessionOptions opts = new OrtSession.SessionOptions();
    opts.setIntraOpNumThreads(threads);
    opts.setInterOpNumThreads(1);
    opts.addConfigEntry("session.intra_op.allow_spinning", "0");
    return opts;
  }

  static OrtSession cpu(ByteBuffer bytes, int threads) throws OrtException {
    try (OrtSession.SessionOptions opts = options(threads)) {
      return OrtEnvironment.getEnvironment().createSession(bytes, opts);
    }
  }

  OrtSession.Result run(Map<String, OnnxTensor> x) throws OrtException {
    return session.run(x);
  }

  public void close() throws OrtException {
    session.close();
  }
}
