"""Original-observation rendering with shared styles and explicit sampling modes."""
import os
import math
import time
import numpy as np
from PySide6 import QtCore,QtGui,QtWidgets
from .display import PALETTE,colorize


def colours(points,mode='elevation'):
    return colorize(points[:,3] if mode=='swath' else points[:,2],'Source swath' if mode=='swath' else 'Bathymetry')[:,:3]


class SoftwareCloud(QtWidgets.QWidget):
    pointPicked=QtCore.Signal(object)
    def __init__(self,parent=None):
        super().__init__(parent);self.setMinimumSize(350,260);self.points=np.empty((0,10));self.yaw=-35.;self.pitch=48.;self.zoom=1.;self.exaggeration=3.;self.mode='elevation';self.last=None;self.screen=None;self.fps=0;self.full_resolution=False;self.top_view=False;self.pan=np.zeros(2);self.style_label='Bathymetry';self.input_size=0;self.selection=np.empty(0,dtype=int)
        self.setToolTip('3D: drag to orbit · Top view: drag to pan · Wheel to zoom · Double-click to pick an original observation')
    def set_points(self,points,full_resolution=False):
        self.full_resolution=bool(full_resolution);self.input_size=len(points)
        self.selection=np.arange(len(points)) if full_resolution or len(points)<=50000 else np.linspace(0,len(points)-1,50000,dtype=int)
        self.points=points if len(self.selection)==len(points) else points[self.selection]
        if len(self.points):
            self.origin=(np.min(self.points[:,:3],axis=0)+np.max(self.points[:,:3],axis=0))/2
            self.base=self.points[:,:3]-self.origin;self.rgb=colours(self.points,self.mode)
        self.screen=None;self.pan[:]=0;self.zoom=1.;self.update()
    def set_values(self,values,style,levels=None):
        values=np.asarray(values)
        if len(values)==self.input_size:values=values[self.selection]
        if len(values)!=len(self.points):raise ValueError('Point colours must match the loaded source observations.')
        self.rgb=colorize(values,style,levels)[:,:3];self.style_label=style;self.update()
    def set_top_view(self,enabled=True):
        self.top_view=enabled;self.pan[:]=0
        if enabled:self.yaw=0.;self.pitch=90.
        else:self.yaw=-35.;self.pitch=48.
        self.update()
    def set_exaggeration(self,value):self.exaggeration=float(value);self.update()
    def paintEvent(self,event):
        start=time.perf_counter();width,height=self.width(),self.height();painter=QtGui.QPainter(self);painter.fillRect(self.rect(),QtGui.QColor('#091421'))
        if len(self.points):
            xyz=self.base.copy();xyz[:,2]*=self.exaggeration;yaw,pitch=np.radians([self.yaw,self.pitch])
            u=xyz[:,0]*np.cos(yaw)-xyz[:,1]*np.sin(yaw);v=xyz[:,0]*np.sin(yaw)+xyz[:,1]*np.cos(yaw)
            vv=v*np.sin(pitch)+xyz[:,2]*np.cos(pitch);depth=v*np.cos(pitch)-xyz[:,2]*np.sin(pitch)
            span=max(float(np.ptp(xyz[:,0])),float(np.ptp(xyz[:,1])),1.);scale=min(width,height)*.82/span*self.zoom
            xx=u*scale+width/2+self.pan[0];yy=-vv*scale+height/2+self.pan[1];self.screen=np.column_stack([xx,yy])
            inside=(xx>=1)&(xx<width-2)&(yy>=1)&(yy<height-2);idx=np.flatnonzero(inside);idx=idx[np.argsort(depth[idx])]
            pixels=np.empty((height,width,4),dtype='u1');pixels[:]=[9,20,33,255];px,py=xx[idx].astype(int),yy[idx].astype(int)
            for dx,dy in [(0,0),(0,1),(1,0),(1,1)]:pixels[py+dy,px+dx,:3]=self.rgb[idx]
            painter.drawImage(0,0,QtGui.QImage(pixels.data,width,height,pixels.strides[0],QtGui.QImage.Format.Format_RGBA8888))
            painter.setPen(QtGui.QColor('#a6bfd1'));mode='FULL ORIGINAL RESOLUTION' if self.full_resolution else 'OVERVIEW SAMPLE'
            painter.drawText(16,height-18,f'{mode} · {len(self.points):,} observations · {self.style_label} · Z ×{self.exaggeration:g}')
        else:
            painter.setPen(QtGui.QColor('#91a9bc'));painter.drawText(self.rect(),QtCore.Qt.AlignmentFlag.AlignCenter,'Open a survey or load an inspection area')
        painter.setPen(QtGui.QColor('#3dd6c6'));painter.drawText(16,26,'TOP VIEW · ORIGINAL POINTS' if self.top_view else '3D · ORIGINAL POINTS');painter.end();self.fps=1/max(time.perf_counter()-start,1e-9)
    def mousePressEvent(self,event):self.last=event.position()
    def mouseMoveEvent(self,event):
        if self.last is not None and event.buttons():
            d=event.position()-self.last
            if self.top_view:self.pan+=np.array([d.x(),d.y()])
            else:self.yaw+=d.x()*.4;self.pitch=float(np.clip(self.pitch+d.y()*.3,5,88))
            self.last=event.position();self.update()
    def mouseReleaseEvent(self,event):self.last=None
    def wheelEvent(self,event):self.zoom=float(np.clip(self.zoom*math.exp(event.angleDelta().y()/1400),.1,50));self.update()
    def mouseDoubleClickEvent(self,event):
        if self.screen is None or not len(self.screen):return
        d=np.sum((self.screen-[event.position().x(),event.position().y()])**2,axis=1);i=int(np.argmin(d))
        if d[i]<=225:self.pointPicked.emit(self.points[i].copy())


def make_cloud(parent=None):
    if os.name!='nt' or os.environ.get('LACUS_SOFTWARE_RENDERER')=='1':return SoftwareCloud(parent)
    try:
        import pyqtgraph.opengl as gl
        class GPUCloud(gl.GLViewWidget):
            pointPicked=QtCore.Signal(object)
            def __init__(self,parent=None):
                super().__init__(parent);self.points=np.empty((0,10));self.mode='elevation';self.exaggeration=3.;self.top_view=False;self.full_resolution=False;self.item=gl.GLScatterPlotItem();self.addItem(self.item);self.setBackgroundColor('#091421');self.origin=np.zeros(3);self.local=np.empty((0,3));self.style_label='Bathymetry';self.setCameraPosition(distance=150,elevation=45,azimuth=-35)
            def set_points(self,points,full_resolution=False):
                self.points=points;self.full_resolution=bool(full_resolution)
                if not len(points):self.item.setData(pos=np.empty((0,3)));return
                self.origin=(np.min(points[:,:3],axis=0)+np.max(points[:,:3],axis=0))/2;self.local=(points[:,:3]-self.origin).astype('f4');self.local[:,2]*=self.exaggeration
                self.item.setData(pos=self.local,color=np.column_stack([colours(points,self.mode)/255,np.ones(len(points))]).astype('f4'),size=2.5,pxMode=True)
                self.setCameraPosition(distance=max(np.ptp(self.local[:,0]),np.ptp(self.local[:,1]),1)*1.3)
            def set_values(self,values,style,levels=None):
                if len(values)!=len(self.points):raise ValueError('Point colours must match observations.')
                self.style_label=style;self.item.setData(color=colorize(values,style,levels).astype('f4')/255)
            def set_exaggeration(self,value):
                self.exaggeration=float(value)
                if len(self.points):
                    self.local[:,2]=((self.points[:,2]-self.origin[2])*value).astype('f4');self.item.setData(pos=self.local)
            def set_top_view(self,enabled=True):
                self.top_view=enabled;self.setCameraPosition(elevation=90 if enabled else 45,azimuth=-90 if enabled else -35);self.update()
            def projectionMatrix(self,region=None,viewport=None):
                viewport=viewport or self.getViewport();region=region or viewport
                if not self.top_view:return super().projectionMatrix(region,viewport)
                x0,y0,w,h=viewport;distance=self.opts['distance'];half=distance*math.tan(math.radians(self.opts['fov'])/2)
                left=half*((region[0]-x0)*2/w-1);right=half*((region[0]+region[2]-x0)*2/w-1)
                bottom=half*h/w*((region[1]-y0)*2/h-1);top=half*h/w*((region[1]+region[3]-y0)*2/h-1)
                matrix=QtGui.QMatrix4x4();matrix.ortho(left,right,bottom,top,distance*.001,distance*1000);return matrix
            def mouseMoveEvent(self,event):
                if self.top_view:
                    pos=event.position();old=getattr(self,'_last_top_pos',pos);delta=pos-old;self._last_top_pos=pos
                    if event.buttons():self.pan(-delta.x(),-delta.y(),0,relative='view')
                else:super().mouseMoveEvent(event)
            def mousePressEvent(self,event):self._last_top_pos=event.position();super().mousePressEvent(event)
            def mouseDoubleClickEvent(self,event):
                if not len(self.points):return
                matrix=np.array((self.projectionMatrix()*self.viewMatrix()).data()).reshape(4,4,order='F');clip=np.column_stack([self.local,np.ones(len(self.local))])@matrix.T
                valid=clip[:,3]>0;ndc=clip[:,:2]/np.where(valid,clip[:,3],np.nan)[:,None];screen=np.column_stack([(ndc[:,0]+1)*self.width()/2,(1-ndc[:,1])*self.height()/2])
                d=np.sum((screen-[event.position().x(),event.position().y()])**2,axis=1)
                if np.any(np.isfinite(d)):
                    i=int(np.nanargmin(d))
                    if d[i]<225:self.pointPicked.emit(self.points[i].copy())
        return GPUCloud(parent)
    except (ImportError,RuntimeError):return SoftwareCloud(parent)
