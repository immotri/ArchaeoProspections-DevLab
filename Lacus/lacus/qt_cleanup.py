"""Release pyqtgraph proxy widgets before Qt destroys their parent windows."""
def close_plots(widget):
    import pyqtgraph as pg
    plots=list(widget.findChildren(pg.PlotWidget))
    for plot in plots:
        if plot.plotItem is not None:plot.setXLink(None);plot.setYLink(None)
    for plot in plots:
        if plot.plotItem is not None:plot.close()
