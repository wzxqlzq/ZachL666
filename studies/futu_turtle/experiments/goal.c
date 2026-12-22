/* Single cash account. Inputs known at the close, fills on next session open. */
#include <math.h>
#include <string.h>
typedef struct {int id,q,exit;double mark,stop,peak;} Pos;
static double up(double a){return ceil(a*100.-1e-9)/100.;}
static double cost(int q,double v,double sec){
 double cap=.005*v;
 return up(fmax(.99,fmin(cap,.0049*q)))+up(fmax(1.,fmin(cap,.005*q)))+up(.003*q)+up(.000003*q)+(sec>0?up(fmax(.01,v*sec)):0.);
}
static double equity(double cash,Pos *p){for(int j=0;j<4;j++)cash+=p[j].q*p[j].mark;return cash;}
static void metric(double *nav,int n,int offset,double *out){
 double prev=offset?nav[offset-1]:60000., peak=prev, dd=0, sum=0, sq=0;
 for(int d=offset;d<offset+n;d++){
  double r=nav[d]/prev-1;sum+=r;sq+=r*r;prev=nav[d];if(prev>peak)peak=prev;if(prev/peak-1<dd)dd=prev/peak-1;
 }
 out[0]=sum/n*sqrt(252.*(n-1)/fmax(1e-24,sq-sum*sum/n));out[1]=dd;
 out[2]=pow(prev/(offset?nav[offset-1]:60000.),252./n)-1;
}
void simulate(int D,int S,int F,int mid,const double *t,const double *rates,const int *buy,const int *market,
 int exitcode,double stop,double risk,double slip,int delay,double *nav,double *res){
 Pos p[4]={{0}};
 double cash=60000; int closed=0, proxy=0, prior=0;double exposure=0;
 for(int d=0;d<D;d++){
  const double *today=t+(long)d*S*F;
  for(int j=0;j<4;j++)if(p[j].q){
   Pos *a=p+j;const double *b=today+a->id*F;cash+=a->q*b[4];
   if(b[6]>=0){cash+=a->q*b[6];if(b[7]>1)proxy++;a->q=0;closed++;continue;}
   if(b[0]>0)a->mark=b[0];
   if(a->exit&&b[0]>0&&b[5]==0){
    double v=b[0]*(1.-slip)*a->q;cash+=v-cost(a->q,v,rates[d]);a->q=0;closed++;
   }
  }
  int signal=d-1-delay;
  if(signal>=0 && market[signal]>0){
   for(int i=0;i<8;i++){
    int id=buy[signal*8+i];if(id<0)break;
    int slot=-1,held=0;
    for(int j=0;j<4;j++){if(!p[j].q){if(slot<0)slot=j;}else if(p[j].id==id)held=1;}
    if(slot<0)break;
    if(held)continue;
    const double *b=today+id*F,*f=t+((long)signal*S+id)*F;
    if(b[0]<=0||b[5]||b[7]!=1)continue;
    double w=risk>0?fmin(.33,risk*f[3]/(2*f[8])):-risk;
    int q=floor(w*nav[signal]/f[3]);
    if(q<=0)continue;
    double price=b[0]*(1.+slip),v=q*price,paid=v+cost(q,v,0);
    if(paid>cash)continue;
    cash-=paid;
    p[slot]=(Pos){id,q,0,b[0],price-stop*f[8],price};
   }
  }
  for(int j=0;j<4;j++)if(p[j].q){
   Pos *a=p+j;const double *b=today+a->id*F;
   if(b[0]==0||b[5])continue;
   a->mark=b[3];if(a->mark>a->peak)a->peak=a->mark;
   int e=0;
   if(exitcode<=4)e=b[2]<b[9+exitcode];
   else if(exitcode<=7)e=b[3]<b[9+exitcode];
   else if(exitcode<=10)e=b[3]<a->peak-(exitcode==8?3.:exitcode==9?5.:8.)*b[8];
   else if(exitcode==11)e=b[3]>b[17];
   else if(exitcode==12)e=b[3]>b[18];
   else if(exitcode==13)e=b[3]>b[19];
   else if(exitcode==14)e=b[3]>b[20];
   a->exit|=e||b[2]<a->stop||market[d]<0;
  }
  nav[d]=equity(cash,p);
  exposure+=1-cash/nav[d];
  if(d==mid-1)prior=closed;
 }
 metric(nav,D,0,res);metric(nav,mid,0,res+3);metric(nav,D-mid,mid,res+6);
 res[9]=closed;res[10]=prior;res[11]=proxy;res[12]=exposure/D;
}

