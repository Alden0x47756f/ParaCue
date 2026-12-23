package org.paracue.beta;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.*;
import android.graphics.*;
import android.hardware.camera2.*;
import android.hardware.display.*;
import android.media.*;
import android.media.projection.*;
import android.os.*;
import android.util.Size;
import android.view.*;
import java.nio.ByteBuffer;
import java.util.*;

/**
 * Camera or full display. ImageReader holds the latest frame; evaluation never queues stale frames.
 */
final class Source implements AutoCloseable {
  private final Capture service;
  private final Handler worker;
  private final Display display;
  private ImageReader reader;
  private CameraDevice camera;
  private CameraCaptureSession cameraSession;
  MediaProjection projection;
  private VirtualDisplay virtual;
  private int sensor;
  private boolean front, closed;

  Source(Capture c, Handler worker) {
    service = c;
    this.worker = worker;
    display = c.getSystemService(DisplayManager.class).getDisplay(Display.DEFAULT_DISPLAY);
  }

  private ImageReader make(int w, int h, int format) {
    ImageReader out = ImageReader.newInstance(w, h, format, 3);
    out.setOnImageAvailableListener(
        r -> {
          if (closed || r != reader || service.ending) return;
          try (Image image = r.acquireLatestImage()) {
            if (image != null) service.frame(image);
          } catch (Exception | OutOfMemoryError error) {
            service.fail(error);
          }
        },
        worker);
    return out;
  }

  private void resize(int w, int h) {
    if (closed || w <= 0 || h <= 0) return;
    double scale = Math.min(1, 960.0 / Math.max(w, h));
    int width = Math.max(16, (int) (w * scale) / 2 * 2),
        height = Math.max(16, (int) (h * scale) / 2 * 2);
    if (reader != null && reader.getWidth() == width && reader.getHeight() == height) return;
    int dpi = service.getResources().getConfiguration().densityDpi;
    ImageReader old = reader;
    reader = make(width, height, PixelFormat.RGBA_8888);
    if (virtual == null) {
      virtual =
          projection.createVirtualDisplay(
              "ParaCue",
              width,
              height,
              dpi,
              DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
              reader.getSurface(),
              null,
              worker);
      if (virtual == null) throw new IllegalStateException("无法创建投屏");
    } else {
      virtual.resize(width, height, dpi);
      virtual.setSurface(reader.getSurface());
    }
    if (old != null) old.close();
  }

  void project(Intent consent) {
    projection =
        service
            .getSystemService(MediaProjectionManager.class)
            .getMediaProjection(Activity.RESULT_OK, consent);
    if (projection == null) throw new IllegalStateException("屏幕共享未授权");
    projection.registerCallback(
        new MediaProjection.Callback() {
          @Override
          public void onStop() {
            if (!closed) service.end("屏幕共享已结束");
          }

          @Override
          public void onCapturedContentResize(int w, int h) {
            try {
              resize(w, h);
            } catch (RuntimeException ex) {
              service.fail(ex);
            }
          }
        },
        worker);
    Point size = new Point();
    display.getRealSize(size);
    resize(size.x, size.y);
  }

  @SuppressLint("MissingPermission")
  void camera(boolean selfie) throws CameraAccessException {
    front = selfie;
    CameraManager cm = service.getSystemService(CameraManager.class);
    for (String id : cm.getCameraIdList()) {
      CameraCharacteristics p = cm.getCameraCharacteristics(id);
      if (!Objects.equals(
          p.get(CameraCharacteristics.LENS_FACING),
          selfie
              ? CameraCharacteristics.LENS_FACING_FRONT
              : CameraCharacteristics.LENS_FACING_BACK)) continue;
      Size[] sizes =
          p.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
              .getOutputSizes(ImageFormat.YUV_420_888);
      Size best =
          Collections.min(
              Arrays.asList(sizes),
              Comparator.comparingInt(
                  size -> Math.abs(size.getWidth() - 800) + Math.abs(size.getHeight() - 600)));
      sensor = p.get(CameraCharacteristics.SENSOR_ORIENTATION);
      reader = make(best.getWidth(), best.getHeight(), ImageFormat.YUV_420_888);
      cm.openCamera(
          id,
          new CameraDevice.StateCallback() {
            @Override
            public void onOpened(CameraDevice cam) {
              if (closed) {
                cam.close();
                return;
              }
              camera = cam;
              try {
                Surface surface = reader.getSurface();
                CaptureRequest.Builder b = cam.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                b.addTarget(surface);
                cam.createCaptureSession(
                    Collections.singletonList(surface),
                    new CameraCaptureSession.StateCallback() {
                      @Override
                      public void onConfigured(CameraCaptureSession s) {
                        if (closed) {
                          s.close();
                          return;
                        }
                        cameraSession = s;
                        try {
                          s.setRepeatingRequest(b.build(), null, worker);
                        } catch (Exception ex) {
                          service.fail(ex);
                        }
                      }

                      @Override
                      public void onConfigureFailed(CameraCaptureSession s) {
                        service.end("摄像头配置失败");
                      }
                    },
                    worker);
              } catch (Exception ex) {
                service.fail(ex);
              }
            }

            @Override
            public void onDisconnected(CameraDevice cam) {
              cam.close();
              service.end("摄像头已断开");
            }

            @Override
            public void onError(CameraDevice cam, int code) {
              cam.close();
              service.end("摄像头不可用 · " + code);
            }
          },
          worker);
      return;
    }
    throw new IllegalStateException("未找到摄像头");
  }

  private static int clamp(int n) {
    return Math.max(0, Math.min(255, n));
  }

  Bitmap bitmap(Image image) {
    int w = image.getWidth(), h = image.getHeight();
    Image.Plane[] planes = image.getPlanes();
    ByteBuffer y = planes[0].getBuffer();
    int ys = planes[0].getRowStride();
    if (planes.length == 1) {
      int stride = ys / planes[0].getPixelStride();
      Bitmap padded = Bitmap.createBitmap(stride, h, Bitmap.Config.ARGB_8888);
      if (y.remaining() >= stride * h * 4) padded.copyPixelsFromBuffer(y);
      else {
        ByteBuffer packed = ByteBuffer.allocateDirect(w * h * 4);
        for (int j = 0; j < h; j++) {
          y.limit(j * ys + w * 4).position(j * ys);
          packed.put(y);
        }
        packed.flip();
        Bitmap frame = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        frame.copyPixelsFromBuffer(packed);
        return frame;
      }
      return stride == w ? padded : Bitmap.createBitmap(padded, 0, 0, w, h);
    }
    ByteBuffer u = planes[1].getBuffer(), v = planes[2].getBuffer();
    int us = planes[1].getRowStride(), vs = planes[2].getRowStride();
    int up = planes[1].getPixelStride(), vp = planes[2].getPixelStride();
    int[] pixels = new int[w * h];
    for (int j = 0; j < h; j++)
      for (int i = 0; i < w; i++) {
        int a = 298 * ((y.get(j * ys + i) & 255) - 16) + 128;
        int b = (u.get(j / 2 * us + i / 2 * up) & 255) - 128,
            c = (v.get(j / 2 * vs + i / 2 * vp) & 255) - 128;
        pixels[j * w + i] =
            Color.rgb(
                clamp((a + 409 * c) >> 8),
                clamp((a - 100 * b - 208 * c) >> 8),
                clamp((a + 516 * b) >> 8));
      }
    Bitmap raw = Bitmap.createBitmap(pixels, w, h, Bitmap.Config.ARGB_8888);
    Matrix m = new Matrix();
    m.postRotate((sensor + (front ? 1 : -1) * 90 * display.getRotation() + 360) % 360);
    if (front) m.postScale(-1, 1);
    return Bitmap.createBitmap(raw, 0, 0, w, h, m, true);
  }

  private static void release(Runnable close) {
    try {
      close.run();
    } catch (RuntimeException ex) {
      android.util.Log.w("ParaCue", "release source", ex);
    }
  }

  public void close() {
    closed = true;
    if (cameraSession != null) release(cameraSession::close);
    if (camera != null) release(camera::close);
    if (virtual != null) release(virtual::release);
    if (projection != null) release(projection::stop);
    if (reader != null) release(reader::close);
  }
}
