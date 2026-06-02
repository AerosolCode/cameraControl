#########
# 解説1
#########
import ctypes 
import tisgrabber as tis
import cv2
import os

from datetime import datetime
import shutil
import numpy as np

cameraName      = "DMK 37BUX287"
videoFormat     = "Y800 (640x480)"
fps             = 100.0
exporsureTime   = 1e-5

class cameraControl:
    def __init__(self, ic):
        self.cameraName     = cameraName   
        self.videoFormat    = videoFormat  
        self.fps            = fps          
        self.exporsureTime  = exporsureTime

        #tisgrabber_x64.dllをインポートする
        self.ic = ic
        
        #新しいグラバーハンドルを作成します。
        self.hGrabber = self.ic.IC_CreateGrabber()

        #デバイスをオープンします。
        self.ic.IC_OpenVideoCaptureDevice(self.hGrabber, tis.T(self.cameraName))

        #########
        # 解説3
        #########
        #デバイスが有効か確認
        if(self.ic.IC_IsDevValid(self.hGrabber)):
            #解像度を指定する
            self.ic.IC_SetVideoFormat(self.hGrabber, tis.T(self.videoFormat))
            #フレームレートを指定する
            self.ic.IC_SetFrameRate(self.hGrabber, ctypes.c_float(self.fps))
            
            ##### 解説3-1
            ##################
            # 露光時間
            ##################
            #自動露光時間をオフにする（露光時間を固定化するのに必須）
            exposureauto = ctypes.c_long()
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Exposure"), tis.T("Auto"),
                                    exposureauto)
            
            print("Setting auto exporsure time: {0}".format(exposureauto.value))
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Exposure"), tis.T("Auto"), 0)

            #露光時間を設定する
            self.ic.IC_SetPropertyAbsoluteValue(self.hGrabber, tis.T("Exposure"), tis.T("Value"),
                                        ctypes.c_float(self.exporsureTime))
            expmin = ctypes.c_float()
            expmax = ctypes.c_float()
            exposure = ctypes.c_float()
            #露光時間が設定値になっているか確認
            self.ic.IC_GetPropertyAbsoluteValue(self.hGrabber, tis.T("Exposure"), tis.T("Value"),
                                        exposure)
            self.ic.IC_GetPropertyAbsoluteValueRange(self.hGrabber, tis.T("Exposure"), tis.T("Value"),
                                                expmin, expmax)
            print("Exporsure Time :{0}, range: {1} - {2}".format(exposure.value,
                                                            expmin.value, expmax.value))
            
            ##### 解説3-2
            ##################
            # ゲイン
            ##################
            #自動ゲインをオフにする（ゲインを固定化するのに必須）
            gainauto = ctypes.c_long()
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Gain"), tis.T("Auto"),
                                    gainauto)
            
            print("Setting auto gain: {0}".format(gainauto.value))
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Gain"), tis.T("Auto"), 0)

            #ゲインを10に設定する
            self.ic.IC_SetPropertyAbsoluteValue(self.hGrabber, tis.T("Gain"), tis.T("Value"),
                                        ctypes.c_float(15.0))
            gainmin = ctypes.c_long()
            gainmax = ctypes.c_long()
            gain = ctypes.c_float()
            self.ic.IC_GetPropertyAbsoluteValue(self.hGrabber, tis.T("Gain"), tis.T("Value"), gain)
            self.ic.IC_GetPropertyValueRange(self.hGrabber, tis.T("Gain"), tis.T("Value"),
                                        gainmin, gainmax)
            print("gain {0} range: {1} - {2}".format(gain.value, gainmin.value, gainmax.value))

            ##### 解説3-3
            ##################
            # ライブ出力
            ##################
            #ライブスタート開始　引数：0の時非表示、引数：1の時表示
            #self.ic.IC_StartLive(self.hGrabber, 1)
        else:
            print("Could not open the device.")


    ###############
    # 解説2
    ###############
    class CallbackUserdata(ctypes.Structure):
        def __init__(self):
            self.Value1 = 0
            self.Value2 = 0
            self.BufferSize=200
            self.end = False
            self.firstindex = -1
            
    ###############
    # 解説3
    ###############
    def FrameCallback(self, hGrabber, hMemBuffer, framenumber, pData):
        pData.Value1 = pData.Value1 + 1
        # リングバッファの最初の画像のインデックスを取得します
        if( pData.firstindex == -1 ):
            Index = ctypes.c_long()
            self.ic.IC_MemBufferGetIndex(hMemBuffer, Index)
            pData.firstindex = Index.value

    ###############
    # 解説4
    ###############
    def saveimage(self, hGrabber, i):
        #### 解説4-1
        membuffer = ctypes.c_void_p()
        self.ic.IC_GetMemBuffer(hGrabber,i, membuffer)

        #### 解説4-2
        Width = ctypes.c_long()
        Height = ctypes.c_long()
        BitsPerPixel = ctypes.c_int()
        self.ic.IC_GetMemBufferDescription( membuffer,Width, Height, BitsPerPixel)
        bpp = int(BitsPerPixel.value / 8.0)
        buffer_size = Width.value * Height.value * BitsPerPixel.value

        # イメージデータを取得
        imagePtr = ctypes.c_char_p()
        self.ic.IC_MemBufferGetDataPtr(membuffer, imagePtr)

        imagedata = ctypes.cast(imagePtr,
                                ctypes.POINTER(ctypes.c_ubyte *
                                                buffer_size))
        #### 解説4-3
        # numpy配列を作成します
        image = np.ndarray(buffer=imagedata.contents,
                            dtype=np.uint8,
                            shape=(Height.value,
                                Width.value,
                                bpp))
        #### 解説4-4
        image = cv2.flip(image, 0) #画像を反転させない
        cv2.imwrite("{0}.png".format(i),image) 

        # 空きメモリ、もう必要ありません。
        # 画像はまだリングバッファにあります。
        self.ic.IC_ReleaseMemBuffer( membuffer )
        

    def saveImages(self):
        ##################
        # ライブ停止
        ##################
        #self.ic.IC_StopLive(self.hGrabber)

        ###############
        # 解説5
        ###############
        #ユーザーデータをインスタンス化
        Userdata = self.CallbackUserdata()
        # 関数ポインタを作成
        Callbackfuncptr = self.ic.FRAMEREADYCALLBACKEX(self.FrameCallback)
        #ダイアログ画面を表示
        #hGrabber = tis.openDevice(self.ic)

        ###############
        # 解説6
        ###############
        #### 解説6-1
        #デバイスが有効か確認
        if(self.ic.IC_IsDevValid(self.hGrabber)):

            self.ic.IC_SetFrameReadyCallbackEx(self.hGrabber, Callbackfuncptr, Userdata)
            
            #リングバッファの枚数
            self.ic.IC_SetRingBufferSize(self.hGrabber,Userdata.BufferSize)
            self.ic.IC_SetContinuousMode(self.hGrabber, 0) 
            self.ic.IC_StartLive(self.hGrabber, 0) #ライブスタート開始　引数：0の時非表示、引数：1の時表示
            
            #### 解説6-2
            #リングバッファに200（Userdata.BufferSize）枚撮りためるまで待つ
            while (Userdata.Value1<Userdata.BufferSize):
                cv2.waitKey(1)    
            self.ic.IC_StopLive(self.hGrabber)

            #### 解説6-3
            # 取得した画像を保存する
            for i in range(Userdata.firstindex, Userdata.Value1+Userdata.firstindex-1):
                self.saveimage(self.hGrabber, i)

            #self.ic.IC_StartLive(self.hGrabber, 1) #ライブスタート開始　引数：0の時非表示、引数：1の時表示

            self.ic.IC_StopLive(self.hGrabber)
            self.ic.IC_ReleaseGrabber(self.hGrabber)

        else:
            self.ic.IC_MsgBox(tis.T("No device opened"), tis.T("Callback"))



class cameraLive:
    def __init__(self, ic):
        self.cameraName     = cameraName   
        self.videoFormat    = videoFormat  
        self.fps            = fps          
        self.exporsureTime  = exporsureTime

        #tisgrabber_x64.dllをインポートする
        self.ic = ic
        #新しいグラバーハンドルを作成します。
        self.hGrabber = self.ic.IC_CreateGrabber()

        #デバイスをオープンします。
        self.ic.IC_OpenVideoCaptureDevice(self.hGrabber, tis.T(self.cameraName))

        #########
        # 解説3
        #########
        #デバイスが有効か確認
        if(self.ic.IC_IsDevValid(self.hGrabber)):
            #解像度を指定する
            self.ic.IC_SetVideoFormat(self.hGrabber, tis.T(self.videoFormat))
            #フレームレートを指定する
            self.ic.IC_SetFrameRate(self.hGrabber, ctypes.c_float(self.fps))
            
            ##### 解説3-1
            ##################
            # 露光時間
            ##################
            #自動露光時間をオフにする（露光時間を固定化するのに必須）
            exposureauto = ctypes.c_long()
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Exposure"), tis.T("Auto"),
                                    exposureauto)
            
            print("Setting auto exporsure time: {0}".format(exposureauto.value))
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Exposure"), tis.T("Auto"), 0)

            #露光時間を設定する
            self.ic.IC_SetPropertyAbsoluteValue(self.hGrabber, tis.T("Exposure"), tis.T("Value"),
                                        ctypes.c_float(self.exporsureTime))
            expmin = ctypes.c_float()
            expmax = ctypes.c_float()
            exposure = ctypes.c_float()
            #露光時間が設定値になっているか確認
            self.ic.IC_GetPropertyAbsoluteValue(self.hGrabber, tis.T("Exposure"), tis.T("Value"),
                                        exposure)
            self.ic.IC_GetPropertyAbsoluteValueRange(self.hGrabber, tis.T("Exposure"), tis.T("Value"),
                                                expmin, expmax)
            print("Exporsure Time :{0}, range: {1} - {2}".format(exposure.value,
                                                            expmin.value, expmax.value))
            
            ##### 解説3-2
            ##################
            # ゲイン
            ##################
            #自動ゲインをオフにする（ゲインを固定化するのに必須）
            gainauto = ctypes.c_long()
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Gain"), tis.T("Auto"),
                                    gainauto)
            
            print("Setting auto gain: {0}".format(gainauto.value))
            self.ic.IC_SetPropertySwitch(self.hGrabber, tis.T("Gain"), tis.T("Auto"), 0)

            #ゲインを10に設定する
            self.ic.IC_SetPropertyAbsoluteValue(self.hGrabber, tis.T("Gain"), tis.T("Value"),
                                        ctypes.c_float(15.0))
            gainmin = ctypes.c_long()
            gainmax = ctypes.c_long()
            gain = ctypes.c_float()
            self.ic.IC_GetPropertyAbsoluteValue(self.hGrabber, tis.T("Gain"), tis.T("Value"), gain)
            self.ic.IC_GetPropertyValueRange(self.hGrabber, tis.T("Gain"), tis.T("Value"),
                                        gainmin, gainmax)
            print("gain {0} range: {1} - {2}".format(gain.value, gainmin.value, gainmax.value))

            ##### 解説3-3
            ##################
            # ライブ出力
            ##################
            #ライブスタート開始　引数：0の時非表示、引数：1の時表示
            self.ic.IC_StartLive(self.hGrabber, 1)
        else:
            print("Could not open the device.")


    def closeCamera(self):
        if(self.ic.IC_IsDevValid(self.hGrabber)):
            self.ic.IC_StopLive(self.hGrabber)
            self.ic.IC_ReleaseGrabber(self.hGrabber)
        else:
            print("Could not open the device.")