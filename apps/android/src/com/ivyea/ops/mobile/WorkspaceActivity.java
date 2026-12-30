package com.ivyea.ops.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.*;
import android.widget.*;
import android.text.TextUtils;

import java.util.ArrayList;
import java.util.List;

import com.ivyea.ops.mobile.Computers.Device;

/** Embedded authenticated workspaces. No JS bridge. Notification tokens never enter this activity. */
public final class WorkspaceActivity extends Activity {
    private static final int INK=0xff1c1e23, SOFT=0xff696d77, RED=0xffbe402a, LIGHT=0xfff7f7f8;
    private static final int MATCH=-1, WRAP=-2, PICK=72;
    private final List<Tab> tabs=new ArrayList<>();
    private final String[] routes={"/console","/bots","/inbox","/devices"};
    private final String[] titles={"任务台","Bot","收件箱","设备"};
    private final TextView[] controls=new TextView[4];
    private LinearLayout root,bar;
    private TextView name,origin,counter;
    private ProgressBar progress;
    private FrameLayout surface;
    private Tab current;
    private Tab choosing;
    private ValueCallback<Uri[]> files;
    private boolean resumed;
    private int navigation;

    private int dp(int d) { return Math.round(d*getResources().getDisplayMetrics().density); }
    private LinearLayout line(boolean vertical) {
        LinearLayout l=new LinearLayout(this);
        l.setOrientation(vertical?LinearLayout.VERTICAL:LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }
    private TextView label(String s, int size, int color, boolean bold) {
        TextView t=new TextView(this);
        t.setText(s); t.setTextColor(color); t.setTextSize(size); t.setGravity(Gravity.CENTER);
        if (bold) t.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        t.setSingleLine(); t.setEllipsize(TextUtils.TruncateAt.END);
        return t;
    }
    private TextView action(String title,int size,String desc,View.OnClickListener task) {
        TextView t=label(title,size,INK,true);
        t.setContentDescription(desc); t.setOnClickListener(task); t.setFocusable(true);
        t.setMinHeight(dp(48)); t.setBackgroundResource(android.R.drawable.list_selector_background);
        return t;
    }
    private void message(String s){Toast.makeText(this,s,Toast.LENGTH_SHORT).show();}
    private Computers book() { return new Computers(getSharedPreferences("computers",MODE_PRIVATE)); }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        Device d;
        try { d=book().lookup(getIntent().getStringExtra("device_id")); }
        catch (RuntimeException bad) { d=null; }
        if (d==null) { message("未找到原电脑，请从电脑列表重新打开"); finish(); return; }
        // Avoid showing private content in Recents. No screen capture at the sign-in prompt.
        if (Build.VERSION.SDK_INT>=33) setRecentsScreenshotEnabled(false);
        root=line(true); root.setBackgroundColor(Color.WHITE);
        if (Build.VERSION.SDK_INT>=30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v,insets)->{
                android.graphics.Insets pad=insets.getInsets(WindowInsets.Type.systemBars()|
                        WindowInsets.Type.displayCutout()|WindowInsets.Type.ime());
                v.setPadding(pad.left,pad.top,pad.right,pad.bottom);
                if(bar!=null)bar.setVisibility(insets.isVisible(WindowInsets.Type.ime())?View.GONE:View.VISIBLE);
                return WindowInsets.CONSUMED;
            });
        }
        LinearLayout top=line(false);
        top.setPadding(dp(4),dp(2),dp(4),dp(2));
        top.addView(action("‹",28,"返回",v->back()),dp(48),dp(48));
        LinearLayout identity=line(true);
        name=label("",15,INK,true); origin=label("",11,SOFT,false);
        name.setGravity(Gravity.START); origin.setGravity(Gravity.START);
        origin.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        identity.addView(name,MATCH,WRAP);identity.addView(origin,MATCH,WRAP);
        identity.setOnClickListener(v->chooseComputer()); identity.setFocusable(true);
        identity.setMinimumHeight(dp(48));
        top.addView(identity,new LinearLayout.LayoutParams(0,WRAP,1));
        counter=action("1",14,"打开的窗口",v->windows());
        top.addView(counter,dp(48),dp(48));
        top.addView(action("•••",14,"更多操作",v->more()),dp(48),dp(48));
        root.addView(top,MATCH,WRAP);
        progress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);root.addView(progress,MATCH,dp(2));
        surface=new FrameLayout(this);surface.setBackgroundColor(LIGHT);
        root.addView(surface,new LinearLayout.LayoutParams(MATCH,0,1));
        View rule=new View(this);rule.setBackgroundColor(0xffe8e8ea);root.addView(rule,MATCH,dp(1));
        bar=line(false);bar.setPadding(dp(8),dp(4),dp(8),dp(4));
        for(int i=0;i<titles.length;i++){
            final int j=i;
            controls[i]=action(titles[i],14,titles[i],v->{ if(current!=null)open(current.device,routes[j],false); });
            bar.addView(controls[i],new LinearLayout.LayoutParams(0,dp(48),1));
        }
        root.addView(bar,MATCH,WRAP);setContentView(root);
        if (Build.VERSION.SDK_INT>=33) getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT,this::back);
        open(d,WorkspaceLinks.initial(getIntent().getStringExtra("route")),true);
    }

    private void open(Device device,String route,boolean force) {
        if (!force) for(int index=tabs.size()-1;index>=0;index--){
            Tab t=tabs.get(index);
            if(t.device.id.equals(device.id) && (route.equals(t.section()) ||
                    ("/login".equals(t.section()) && route.equals(t.start)))) { activate(t);return; }
        }
        // Don't evict unsent text just because the user switched to a different computer.
        if(tabs.size()>=5){
            new AlertDialog.Builder(this).setTitle("已打开 5 个窗口")
                .setMessage("先关闭一个窗口，再打开新的工作区。未发送的输入将留在原窗口中。")
                .setPositiveButton("管理窗口",(a,b)->windows()).setNegativeButton("取消",null).show();
            return;
        }
        Tab tab;
        try { tab=new Tab(device,route); }
        catch (RuntimeException unavailable) {
            new AlertDialog.Builder(this).setTitle("无法启动工作区")
                .setMessage("请在系统中启用并更新 Android System WebView 后重试。")
                .setPositiveButton("知道了",(a,b)->{if(current==null)finish();}).show();
            return;
        }
        tabs.add(tab);surface.addView(tab.panel,MATCH,MATCH);activate(tab);tab.load(tab.start);
    }

    private void activate(Tab t) {
        navigation++;
        if(current!=null && current!=t){
            current.web.clearFocus();
            getSystemService(android.view.inputmethod.InputMethodManager.class)
                    .hideSoftInputFromWindow(current.web.getWindowToken(),0);
            current.web.onPause();
            current.panel.setVisibility(View.GONE);
        }
        tabs.remove(t);tabs.add(t);
        current=t; t.panel.setVisibility(View.VISIBLE); if(resumed)t.web.onResume();
        name.setText(t.device.name+"  ▾"); origin.setText(t.device.address());
        counter.setText("▢ "+tabs.size()); counter.setContentDescription("已打开 "+tabs.size()+" 个窗口");
        paint(t);
    }
    private void paint(Tab t) {
        if(t!=current)return;
        String section=t.section();
        progress.setProgress(t.web.getProgress());
        progress.setVisibility(t.web.getProgress()>=100||t.error?View.INVISIBLE:View.VISIBLE);
        for(int i=0;i<controls.length;i++){
            boolean on=routes[i].equals(section);
            TextView c=controls[i]; c.setSelected(on); c.setTextColor(on?RED:SOFT);
            GradientDrawable b=new GradientDrawable(); b.setCornerRadius(dp(13));b.setColor(on?0xffffeee7:Color.TRANSPARENT);
            c.setBackground(b);
        }
    }
    private void chooseComputer(){
        if(current==null)return;
        final ArrayList<Device> list=book().items;
        String[] items=new String[list.size()];
        for(int i=0;i<list.size();i++){
            Device d=list.get(i); items[i]=(d.id.equals(current.device.id)?"✓  ":"")+d.name+"\n"+d.address();
        }
        new AlertDialog.Builder(this).setTitle("切换电脑").setItems(items,(a,i)->{
            Device other=list.get(i);
            if(other.id.equals(current.device.id))return;
            for(int index=tabs.size()-1;index>=0;index--){
                Tab tab=tabs.get(index);
                if(WorkspaceLinks.sameDevice(tab.device.id,tab.device.endpoint,other.id,other.endpoint)){
                    activate(tab);return;
                }
            }
            open(other,"/devices",true);
        }).setNegativeButton("取消",null).show();
    }
    private void windows(){
        String[] items=new String[tabs.size()];
        for(int i=0;i<tabs.size();i++){
            Tab t=tabs.get(i);
            String label="工作台";
            for(int j=0;j<routes.length;j++)if(routes[j].equals(t.section()))label=titles[j];
            if("/terminal".equals(t.section()))label="终端";
            if("/login".equals(t.section()))label="登录";
            items[i]=(t==current?"✓  ":"")+t.device.name+"  ·  "+label+(t.error?"（离线）":"")+"\n"+t.device.address();
        }
        new AlertDialog.Builder(this).setTitle("工作窗口").setItems(items,(a,i)->activate(tabs.get(i)))
            .setNeutralButton("关闭当前窗口",(a,b)->closeTab()).setNegativeButton("取消",null).show();
    }
    private void more(){
        if(current==null)return;
        new AlertDialog.Builder(this).setTitle(current.device.address()).setItems(new String[]{
            "新开任务台","服务器终端","切换电脑","刷新当前窗口","关闭当前窗口","返回电脑列表"
        },(a,i)->{
            if(i==0)open(current.device,"/console",true);
            if(i==1)open(current.device,"/terminal",false);
            if(i==2)chooseComputer();
            if(i==3){
                Tab tab=current;
                if(tab.error)tab.retry();
                else new AlertDialog.Builder(this).setTitle("刷新「"+tab.device.name+"」？")
                    .setMessage("未发送的文字和附件可能丢失。")
                    .setNegativeButton("取消",null)
                    .setPositiveButton("刷新",(dlg,which)->{if(tab==current)tab.retry();}).show();
            }
            if(i==4)closeTab();
            if(i==5)exit();
        }).show();
    }
    private void confirmClose(String title,Runnable yes){
        new AlertDialog.Builder(this).setTitle(title)
            .setMessage("未发送的输入可能丢失。电脑上已经开始的任务会继续运行。")
            .setNegativeButton("取消",null).setPositiveButton("关闭",(a,b)->yes.run()).show();
    }
    private void closeTab(){
        if(tabs.size()<2){exit();return;}
        Tab old=current;
        confirmClose("关闭「"+old.device.name+"」的当前窗口？",()->{
            if(current!=old)return;
            tabs.remove(old);
            Tab next=tabs.get(tabs.size()-1);
            for(Tab t:tabs)if(t.device.id.equals(old.device.id))next=t;
            activate(next);old.dispose();
        });
    }
    private void exit(){confirmClose("关闭全部 "+tabs.size()+" 个窗口并返回电脑列表？",this::finish);}
    private void back(){
        if(current==null){finish();return;}
        Tab tab=current;
        String url=tab.web.getUrl();
        if(tab.error || !tab.allowed(url)){historyBack(tab);return;}
        int turn=++navigation;
        // The page can consume Back to dismiss its own dialog. No native bridge,
        // simulated keypresses, or access to the contents of form fields.
        tab.web.evaluateJavascript("!window.dispatchEvent(new Event('ivyea:back',{cancelable:true}))", answer->{
            if(!resumed || turn!=navigation || current!=tab || !url.equals(tab.web.getUrl()))return;
            if(!"true".equals(answer))historyBack(tab);
        });
    }
    private void historyBack(Tab tab){
        if(tab.web.canGoBack()){ tab.clearError();tab.web.goBack(); }
        else if(tabs.size()>1)windows();
        else exit();
    }
    @SuppressWarnings("deprecation")
    @Override public void onBackPressed(){back();}
    @Override protected void onResume(){
        super.onResume(); resumed=true;
        if(current==null)return;
        Computers latest;
        try{latest=book();}catch(RuntimeException e){finish();return;}
        for(int i=tabs.size()-1;i>=0;i--){
            Tab t=tabs.get(i);
            Device d=latest.lookup(t.device.id);
            if(d==null || !WorkspaceLinks.sameDevice(t.device.id,t.device.endpoint,d.id,d.endpoint)){
                tabs.remove(i);
                if(t==current)current=null;
                t.dispose();
            } else t.device.name=d.name;
        }
        if(tabs.isEmpty()){finish();return;}
        if(current==null){
            message("原电脑已移除，请核对当前电脑。");
            activate(tabs.get(tabs.size()-1));
            windows();
            return;
        }
        counter.setText("▢ "+tabs.size());
        counter.setContentDescription("已打开 "+tabs.size()+" 个窗口");
        name.setText(current.device.name+"  ▾");
        current.web.onResume();
    }
    @Override protected void onPause(){
        navigation++;
        resumed=false; if(current!=null)current.web.onPause();
        if(current!=null)CookieManager.getInstance().flush(); super.onPause();
    }
    @Override protected void onDestroy(){
        if(files!=null)files.onReceiveValue(null);
        for(Tab t:tabs)t.dispose();
        tabs.clear();current=null;super.onDestroy();
    }

    @Override protected void onActivityResult(int req,int result,Intent data){
        if(req!=PICK){super.onActivityResult(req,result,data);return;}
        ValueCallback<Uri[]> cb=files;files=null;
        Tab owner=choosing;choosing=null;
        if(cb==null)return;
        Uri[] picked=null;
        if(owner!=null && owner==current && !owner.error && owner.allowed(owner.web.getUrl())
                && result==RESULT_OK && data!=null) {
            ArrayList<Uri> safe=new ArrayList<>();
            if(data.getClipData()!=null){
                for(int i=0;i<data.getClipData().getItemCount() && i<16;i++)
                    addSelection(safe,data.getClipData().getItemAt(i).getUri());
            }else addSelection(safe,data.getData());
            if(!safe.isEmpty()) picked=safe.toArray(new Uri[0]);
        }
        cb.onReceiveValue(picked);
    }
    private void addSelection(List<Uri> safe,Uri uri) {
        if(uri!=null && "content".equals(uri.getScheme()) && uri.getAuthority()!=null &&
            !uri.getAuthority().startsWith(getPackageName()) &&
            checkUriPermission(uri,android.os.Process.myPid(),android.os.Process.myUid(),
                Intent.FLAG_GRANT_READ_URI_PERMISSION)==android.content.pm.PackageManager.PERMISSION_GRANTED)
            safe.add(uri);
    }

    private final class Tab {
        final Device device;
        final WebView web;
        final FrameLayout panel;
        final String start;
        String last;
        boolean error;
        final ScrollView offline;
        boolean allowed(String url){return WorkspaceLinks.staysOn(device.endpoint,url);}
        String section(){return WorkspaceLinks.section(device.endpoint,web.getUrl());}
        void load(String path){ clearError();last=device.endpoint.origin+path; web.loadUrl(last); }
        void retry(){
            clearError();
            if(allowed(last))web.loadUrl(last);
            else load(start);
        }
        void clearError(){error=false;offline.setVisibility(View.GONE);web.setVisibility(View.VISIBLE);}
        void showError(){
            error=true;web.setVisibility(View.INVISIBLE);offline.setVisibility(View.VISIBLE);paint(this);
        }
        void dispose(){surface.removeView(panel);panel.removeView(web);web.stopLoading();web.destroy();}
        @SuppressWarnings("deprecation")
        Tab(Device d,String path){
            device=d;start=path;panel=new FrameLayout(WorkspaceActivity.this);
            web=new WebView(WorkspaceActivity.this);panel.addView(web,MATCH,MATCH);
            offline=new ScrollView(WorkspaceActivity.this);offline.setFillViewport(true);
            LinearLayout info=line(true);info.setPadding(dp(18),dp(16),dp(18),dp(16));
            info.setGravity(Gravity.CENTER);info.setBackgroundColor(LIGHT);
            offline.addView(info);
            TextView host=label(d.address(),14,SOFT,false);
            host.setSingleLine(false);host.setEllipsize(null);
            info.addView(label("暂时无法打开工作台",18,INK,true),MATCH,dp(48));
            info.addView(host,MATCH,WRAP);
            TextView help=label("请检查电脑是否在线、网络能否访问该地址，以及站点证书是否有效。",14,SOFT,false);
            help.setSingleLine(false);help.setPadding(dp(10),dp(12),dp(10),dp(14));info.addView(help,MATCH,WRAP);
            info.addView(action("重新连接",16,"重新连接",v->retry()),MATCH,dp(50));
            info.addView(action("切换电脑",14,"切换电脑",v->chooseComputer()),MATCH,dp(48));
            info.addView(action("返回电脑列表",14,"返回电脑列表",v->exit()),MATCH,dp(48));
            panel.addView(offline,MATCH,MATCH);offline.setVisibility(View.GONE);
            WebSettings settings=web.getSettings();
            settings.setJavaScriptEnabled(true);settings.setDomStorageEnabled(true);
            settings.setAllowFileAccess(false);settings.setAllowContentAccess(false);
            settings.setAllowFileAccessFromFileURLs(false);settings.setAllowUniversalAccessFromFileURLs(false);
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
            settings.setSupportMultipleWindows(false);settings.setJavaScriptCanOpenWindowsAutomatically(false);
            settings.setSafeBrowsingEnabled(true);settings.setMediaPlaybackRequiresUserGesture(true);
            CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
            web.setWebViewClient(new WebViewClient(){
                @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req){
                    if(allowed(req.getUrl().toString()))return false;
                    if(req.isForMainFrame() && current==Tab.this)
                        message("此链接不属于当前工作台，已阻止跳转");
                    return true;
                }
                @Override public WebResourceResponse shouldInterceptRequest(WebView view,WebResourceRequest req){
                    if(req.isForMainFrame() && !allowed(req.getUrl().toString()))
                        return new WebResourceResponse("text/plain","UTF-8",new java.io.ByteArrayInputStream(new byte[0]));
                    return null;
                }
                @Override public void onPageStarted(WebView v,String url,android.graphics.Bitmap icon){
                    if(!allowed(url)){v.stopLoading();showError();return;}
                    if(current==Tab.this)navigation++;
                    last=url; clearError();paint(Tab.this);
                }
                @Override public void onPageFinished(WebView v,String url){
                    if(!allowed(url))showError();
                    paint(Tab.this);
                }
                @Override public void doUpdateVisitedHistory(WebView v,String url,boolean reload){
                    if(current==Tab.this)navigation++;
                    if(allowed(url))last=url;
                    paint(Tab.this);
                }
                @Override public void onReceivedError(WebView view,WebResourceRequest r,WebResourceError e){
                    if(r.isForMainFrame())showError();
                }
                @Override public void onReceivedHttpError(WebView v,WebResourceRequest r,WebResourceResponse e){
                    if(r.isForMainFrame() && e.getStatusCode()>=400)showError();
                }
                @Override public void onReceivedSslError(WebView v,SslErrorHandler handler,android.net.http.SslError e){
                    handler.cancel();if(v.getUrl()!=null && v.getUrl().equals(e.getUrl()))showError();
                }
            });
            web.setWebChromeClient(new WebChromeClient(){
                @Override public void onProgressChanged(WebView v,int value){paint(Tab.this);}
                @Override public boolean onJsConfirm(WebView v,String url,String text,JsResult result){
                    String page=v.getUrl();
                    if(!resumed || current!=Tab.this || error || !allowed(url) || !allowed(page)){
                        result.cancel();return true;
                    }
                    int turn=navigation;
                    new AlertDialog.Builder(WorkspaceActivity.this)
                        .setTitle(device.name+"\n"+device.address()).setMessage(text)
                        .setNegativeButton("取消",(dlg,i)->result.cancel())
                        .setOnCancelListener(dlg->result.cancel())
                        .setPositiveButton("确认",(dlg,i)->{
                            if(resumed && current==Tab.this && !error && turn==navigation &&
                                    page.equals(v.getUrl()))result.confirm();
                            else result.cancel();
                        }).show();
                    return true;
                }
                @Override public void onPermissionRequest(PermissionRequest request){request.deny();}
                @Override public boolean onShowFileChooser(WebView v,ValueCallback<Uri[]> cb,FileChooserParams args){
                    if(current!=Tab.this || !allowed(v.getUrl()) || files!=null)return false;
                    Intent intent=new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE);
                    String[] accept=args.getAcceptTypes();
                    intent.setType("*/*");
                    if(accept!=null && accept.length==1 && accept[0].startsWith("image/"))intent.setType("image/*");
                    intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE,args.getMode()==FileChooserParams.MODE_OPEN_MULTIPLE);
                    files=cb;choosing=Tab.this;
                    try {startActivityForResult(intent,PICK);}
                    catch(ActivityNotFoundException e){files=null;choosing=null;cb.onReceiveValue(null);message("系统没有可用的文件选择器");}
                    return true;
                }
            });
        }
    }
}
