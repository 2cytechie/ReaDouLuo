JSON.stringify((function(){
  var out={};
  var U=com.game.model.UserObj.ins;
  var pi=U.playerInfo;
  out.server=U._serverName||'';
  out.name=pi._nickName||pi._playerName||'';
  // VIP 等级
  try{ out.vip=(pi._vipInfo&&pi._vipInfo.tmpVipLv)||0; }catch(e){ out.vip=0; }
  // 账号唯一标识：uid（一行一个账号的稳定排序依据）
  try{ out.uid=(typeof s_x5webApp!=='undefined'&&s_x5webApp&&s_x5webApp.uid)?String(s_x5webApp.uid):('pid'+(pi._personId?pi._personId.low:0)); }catch(e){ out.uid=''; }
  // 钻石 = _gold（Long 或 number）
  try{
    var g=pi._gold;
    out.diamond=(g&&typeof g==='object')?(g.low||0):(g||0);
  }catch(e){ out.diamond=0; }
  // 五角色：getAllPlayerInfo（含等级 level 和段位 levelShow）
  var roles=[];
  try{
    var ps=U.getAllPlayerInfo();
    for(var p=0;p<ps.length&&p<5;p++){
      roles.push({lv:ps[p]._level||ps[p].level||0, st:ps[p].levelShow||0});
    }
  }catch(e){}
  // 兜底：RoleList（纯等级，段位留 0）
  while(roles.length<5){
    var t=roles.length-1, lvo=0;
    try{
      var tm=(t<0)?(com.game.model.RoleList.ins._player)
                 :((com.game.model.RoleList.ins._teammate||[])[t]);
      lvo=(tm&&(tm.preLevel||tm._level))||0;
    }catch(e){}
    roles.push({lv:lvo, st:0});
  }
  out.roles=roles;
  // 全队战力（五角色总和）
  try{
    var pw=0, ps2=U.getAllPlayerInfo();
    for(var q=0;q<ps2.length;q++){ pw+=(ps2[q]._fightPower||0); }
    out.power=pw;
  }catch(e){ out.power=0; }
  // ★ 威望·龙骸（itemId 1056051）：当作货币统计
  //   数据在龙骨背包 com.game.keel.KeelModel.ins.bagData，
  //   同一物品可能占多格，需累加。
  try{
    var keelMod=com.game.keel.KeelModel;
    var km=keelMod.ins||keelMod._ins;
    var kbd=(km&&km.bagData)||[];
    var total=0;
    for(var kk=0;kk<kbd.length;kk++){
      var kit=kbd[kk];
      if(!kit) continue;
      var kmid=Number(kit.itemModeId)||0;
      if(kmid===1056051){
        total += (Number(kit.num)||0);
      }
    }
    out.prestigeDragonBone = total;
  }catch(e){ out.prestigeDragonBone = 0; }

  // ★ 威望·秘法（赛季币）：不写死 itemId
  //   赛季币 id 由配置下发（当前赛季 M.coinItem = 912200「威望·光明」），
  //   换赛季会变成别的 id，所以按【配置名】匹配：
  //   遍历背包 + 仓库，凡是名字里同时含「威望」和「秘法」的都累加。
  try{
    var CFG3 = com.game.bag.model.BagCfgObj.ins;
    var B3   = com.game.bag.model.BagModel.ins;
    var mifaTotal = 0;
    var mifaHit = {};

    function _scanMifa(arr){
      if(!arr || !arr.length) return;
      for(var i=0;i<arr.length;i++){
        var v=arr[i]; if(!v) continue;
        var id=(typeof v.itemModeId==='object')?(v.itemModeId?v.itemModeId.low:0):v.itemModeId;
        if(!id) continue;
        var cfg=null;
        try{ cfg=CFG3.getItemById(id); }catch(e){}
        if(!cfg) continue;
        var nm=String(cfg._chinaname||cfg.chinaname||'');
        if(nm.indexOf('威望')<0 || nm.indexOf('秘法')<0) continue;
        // 排除礼包类（「威望▪秘法宝箱Ⅰ/Ⅱ/Ⅲ」），只统计货币本身
        if(nm.indexOf('宝箱')>=0 || nm.indexOf('礼包')>=0 ||
           nm.indexOf('福袋')>=0 || nm.indexOf('豪礼')>=0) continue;
        var num=(typeof v.num==='object')?(v.num?v.num.low:0):(v.num||0);
        mifaTotal += (Number(num)||0);
        mifaHit[id]=nm;
      }
    }
    try{ _scanMifa(B3.propsList); }catch(e){}
    try{ _scanMifa(B3._equipList); }catch(e){}
    try{ _scanMifa(B3.gemList); }catch(e){}
    try{ _scanMifa(B3.medicineList); }catch(e){}
    try{ _scanMifa(B3._boneList); }catch(e){}
    try{
      var WM3=com.game.warehouse.model.WarehouseModel;
      if(WM3&&WM3.ins) _scanMifa(WM3.ins.warehouseData);
    }catch(e){}

    // 赛季币本身也查一遍（SeasonShopModel.m_coinItem 指向当前赛季币）
    // 注意：若背包里已经扫到同一个 id，说明数量已计入，不能重复加。
    try{
      var SSM=com.game.seasonShop.model.SeasonShopModel;
      var smM=SSM?SSM.ins:null;
      var coinId=smM?Number(smM.m_coinItem||0):0;
      if(coinId){
        var ccfg=CFG3.getItemById(coinId);
        var cnm=ccfg?String(ccfg._chinaname||ccfg.chinaname||''):'';
        if(cnm.indexOf('威望')>=0 && cnm.indexOf('秘法')>=0 && !mifaHit[coinId]){
          var cnum=0;
          try{ cnum=B3.getItemNumByModelId(coinId)||0; }catch(e){}
          if(Number(cnum)>0){ mifaTotal += Number(cnum); mifaHit[coinId]=cnm; }
        }
      }
    }catch(e){}

    out.prestigeMifa = mifaTotal;
    out.prestigeMifaHit = mifaHit;
  }catch(e){ out.prestigeMifa = 0; out.prestigeMifaHit = {}; }
  // 中枢养成物品（18 类）：mid -> {cat, name, num, can}
  try{
    var m=com.game.crossServerTransaction.control.CrossServerTransactionControl.ins._$get_model();
    var bd=m.getBagData();
    var BC=com.game.bag.model.BagCfgObj.ins;
    var items={};
    for(var i=0;i<bd.length;i++){
      var arr=bd[i]; if(!arr) continue;
      for(var j=0;j<arr.length;j++){
        var it=arr[j]; if(!it) continue;
        var mid=(typeof it._id==='object')?(it._id?it._id.low:0):it._id;
        if(!mid) continue;
        var g2=items[mid];
        if(!g2){ g2=items[mid]={cat:i, name:('mid'+mid), num:0, can:0, src:'中枢'}; }
        var n=it._num||0;
        g2.num+=n;
        if(it._isCan) g2.can+=n;
        if(g2.name.indexOf('mid')===0){
          try{
            var cfg=BC.getItemById(mid);
            var nm=cfg?(cfg._chinaname||cfg.chinaname):null;
            if(nm) g2.name=nm;
          }catch(e){}
        }
      }
    }
    out.items=items;
  }catch(e){ out.itemsErr=String(e); }

  // ===== 可赠送道具（背包 + 仓库 + 魂核背包）=====
  // 判据来自客户端源码 ItemTipsControl 点赠送按钮(id=44)：
  //   vo.present === 1  &&  cfg.canGive === 1
  try{
    var CFG2 = com.game.bag.model.BagCfgObj.ins;
    var B2   = com.game.bag.model.BagModel.ins;
    var HCFG2 = null;
    try{ HCFG2 = com.game.wuhunReal.model.WuHunRealCfgObj.ins; }catch(e){}
    if(!HCFG2){ try{ HCFG2 = com.game.wuhunReal.WuHunRealCfgObj.ins; }catch(e){} }

    function pushGift(arr, where, res, srcTag){
      if(!arr || !arr.length) return;
      for(var i=0;i<arr.length;i++){
        var v=arr[i]; if(!v) continue;
        var id=(typeof v.itemModeId==='object')?(v.itemModeId?v.itemModeId.low:0):v.itemModeId;
        if(!id) continue;
        var cfg=null;
        try{ cfg=CFG2.getItemById(id); }catch(e){}
        var cg=cfg?(cfg.canGive||0):0;
        var pres=v.present||0;
        if(cg!==1||pres!==1) continue;
        var num=(typeof v.num==='object')?(v.num?v.num.low:0):(v.num||0);
        var star=-1;
        try{
          if(HCFG2){ var hc=HCFG2.getHunheById(id); if(hc) star=hc.starNum||0; }
        }catch(e){}
        var nm=cfg?(cfg._chinaname||cfg.chinaname||('mid'+id)):('mid'+id);
        var key=String(900000000+id);
        var g=res[key];
        if(!g){ g=res[key]={cat:90, name:nm, num:0, can:0, where:where, star:star, src:srcTag}; }
        g.num+=num;
        g.can+=num;
      }
    }

    var gifts={};
    pushGift(B2.propsList,    '背包', gifts, '背包');
    pushGift(B2._equipList,   '背包', gifts, '背包');
    pushGift(B2.gemList,      '背包', gifts, '背包');
    pushGift(B2.medicineList, '背包', gifts, '背包');
    pushGift(B2._boneList,    '背包', gifts, '背包');
    try{
      var WM2=com.game.warehouse.model.WarehouseModel;
      pushGift((WM2&&WM2.ins)?WM2.ins.warehouseData:null, '仓库', gifts, '背包');
    }catch(e){}
    // 魂核 —— 数据源是 WuHunRealModel（魂核/武魂真身模块），
    // 由玩家上线大包 e.hunheBag 经 initBagData() 填充，任何界面都能读。
    // （实测：com.game.wuhunReal.WuHunRealControl.ins.model._hunheBagData）
    try{
      var WRC=com.game.wuhunReal.WuHunRealControl;
      if(WRC&&WRC.ins&&WRC.ins.model){
        var hb=WRC.ins.model._hunheBagData;
        if(hb) pushGift(hb, '魂核', gifts, '魂核');
      }
    }catch(e){ out.hunheErr=String(e); }

    // 合并进 out.items
    for(var gk in gifts){
      var gv=gifts[gk];
      if(!out.items) out.items={};
      out.items[gk]={cat:gv.cat, name:gv.name, num:gv.num, can:gv.can,
                     where:gv.where, star:gv.star, src:gv.src};
    }
    out.giftCount=0;
    for(var gc in gifts){ out.giftCount++; }
  }catch(e){ out.giftErr=String(e); }

  return out;
})())